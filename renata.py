"""
Projeto Renata — Simulador do atendimento comercial de WhatsApp (DF-WA-RENATA-001).
====================================================================================
MODO DE SIMULAÇÃO — nenhuma mensagem real é enviada a clientes, nenhuma
configuração é alterada e nenhum atendimento automático é ativado.

Fonte: ESPECIFICACAO-PROJETO-RENATA.md (marketing Sete, chat "Automação WhatsApp",
10/12/2026). Executor: brow. Atendente: Renata. Produtor: Alex.

ENCAMINHAMENTO (esclarecimento do Adilson, 10/12/2026): brow e Alex usam o
MESMO WhatsApp Business — o número (81) 99818-8297. NÃO há canal separado de
encaminhamento. Quando a qualificação termina, a Renata posta a ficha
comercial NO MESMO CHAT do cliente (para o Alex ler quando abrir a conversa)
e envia a mensagem de passagem ao cliente; depois a automação suspende e o
Alex assume. A ficha NÃO contém nenhum valor (V2.2, 11/12/2026 — a Renata
nunca trata de valores; só o Alex).

ACESSO (esclarecimento do Adilson, 10/12/2026): o brow acessa o WhatsApp
Business pelo WhatsApp Web NA NUVEM do brow (navegador próprio do brow, no
servidor, independente do PC do Adilson). O vínculo inicial exige escanear um
QR code uma vez com o celular do Business (Adilson ou Alex); depois o brow lê
e responde sozinho. A sessão pode expirar e aí precisa de novo QR. A API
oficial do WhatsApp NÃO é o caminho — ela tiraria o número do aplicativo e o
Alex não usaria mais no celular.
ACESSO CONFIRMADO em 10/12/2026 ~14:39: o Adilson digitou o código no celular
do Business e o vínculo funcionou — sessão ativa na conta Business
"Acessoria DF" (difernandezoficial), número (81) 99818-8297, com 36 conversas
não lidas no momento. PROTEÇÃO: a automação NÃO dispara mensagens para essas
36 conversas existentes; ela atende mensagens comerciais novas (pós-ativação)
e retoma atendimentos que ela mesma iniciou. Implementado como marca d'água
de ativação (`ativacao_em`): mensagens recebidas antes da ativação são
ignoradas.

O que este módulo faz:
- Máquina de estados por contato (memória individual, sem repetir perguntas,
  retoma atendimento interrompido).
- Fluxo de 13 etapas com as mensagens EXATAS da especificação (seção 5).
- Regras de formação (seção 5, etapa 11) e de sonorização (seção 7).
- A Renata NUNCA trata de valores (V2.2, 11/12/2026 — decisão do Adilson):
  nenhuma tabela de preços existe no contexto dela; só o Alex trata de
  preços, cachê, negociação e propostas com valor.
- Ficha comercial "NOVO LEAD — DI FERNANDEZ" (seção 8).
- Status de CRM 01–09 (seção 9), proteção contra duplicadas, suspensão quando
  um humano assume, e follow-ups 24h / 72h / 7 dias (seção 10).
- Consulta de disponibilidade no Google Agenda (seção 5, etapa 04): um show na
  mesma data NÃO significa indisponível; nunca confirma disponibilidade nem
  reserva data sem autorização humana.

Uso (simulação):
    from renata import Renata
    r = Renata()
    r.processar("5511999990001", "m1", "Boa tarde, quanto custa um show?")
    r.processar("5511999990001", "m2", "Já conheço vocês")
    ...
    print(r.gerar_ficha("5511999990001"))
    print(r.verificar_followups(agora))
"""

import json
import os
import re
import subprocess
import threading
import unicodedata
from datetime import datetime, timedelta

# RENATA V2.2.3 — adaptador de modelo de linguagem (renata_llm.py).
# Importação tolerante: o módulo principal funciona sem ele (o adaptador
# fica desligado por padrão; sem chave de API não há chamada real).
try:
    from renata_llm import (config_llm, interpretar_llm, mesclar_llm,
                            interpretar_llm_auditado, validar_central,
                            mesclar_prioridade,
                            _suporte_textual as _suporte_textual_llm)
    _LLM_DISPONIVEL = True
except ImportError:  # pragma: no cover - adaptador ausente
    _LLM_DISPONIVEL = False
# RENATA V2.4 — Luna condutora (renata_condutora.py): decisão estruturada
# + validação determinística de saída + métricas. Importação tolerante.
try:
    from renata_condutora import (
        decidir_condutora, validar_mensagem_condutora,
        detectar_instrucao_indevida, MetricasCondutora)
    _CONDUTORA_DISPONIVEL = True
except ImportError:  # pragma: no cover
    _CONDUTORA_DISPONIVEL = False
    decidir_condutora = validar_mensagem_condutora = None
    detectar_instrucao_indevida = MetricasCondutora = None
    config_llm = interpretar_llm = mesclar_llm = None
    interpretar_llm_auditado = validar_central = mesclar_prioridade = None
    _suporte_textual_llm = None

# RENATA V2.2.5 — tolerância ortográfica nas unidades de tempo
# (texto_utils.py, Damerau-Levenshtein): "2 goras" → "2 horas".
# Importação tolerante como a do LLM: sem o módulo, a extração de tempo
# segue sem a correção (nunca trava o atendimento).
try:
    from texto_utils import corrigir_unidade_tempo, parecido
    _TEXTO_UTILS_DISPONIVEL = True
except ImportError:  # pragma: no cover - módulo ausente
    _TEXTO_UTILS_DISPONIVEL = False
    corrigir_unidade_tempo = parecido = None

AUTOMATION_ID = "DF-WA-RENATA-001"
NOME_AUTOMACAO = "Atendimento Comercial Di Fernandez"
EXECUTOR = "Brow"
ATENDENTE = "Renata"
PRODUTOR = "Alex"
AGENDA_SHOWS_ID = "carinalho@gmail.com"  # Google Agenda "AGENDA DF" (validada 10/12/2026)

# ---------------------------------------------------------------------------
# Mensagens EXATAS da especificação (seção 5 e seção 7 e seção 10)
# ---------------------------------------------------------------------------
# RENATA V2.3 — VOZ (instrução direta do Adilson, 11/12/2026 ~22:58):
# mensagens curtas (1–2 linhas), calorosas e informais, com a cara dele
# ("meu amigo", direto), emoji com moderação. Nada de textão corporativo.
# O RESUMO mantém a organização; só abertura/fechamento ganham o tom leve.
MSG_RECEPCAO = (
    "Oii, tudo bem? 😊 Prazer, sou a Renata, da equipe do Di Fernandez. "
    "Me conta, como posso te ajudar?"
)
# RENATA V2.2 — humanização (marketing + estilo do Adilson, 11/12/2026):
# quando o nome do cliente já é conhecido, a saudação usa o nome
# ("Oii, Pedro! ..."). Sem nome, a saudação padrão (MSG_RECEPCAO).
# O texto personalizado mantém "Prazer, sou a Renata" para não quebrar
# os testes que verificam a saudação por esse trecho.
# RENATA V2.2.2 — adaptação do tom ao perfil do cliente (marketing,
# parecer 11/12/2026 ~16:28): humanização é demonstrar atenção ao que o
# cliente diz — não é só emoji, alongamento ou "meu amigo" para todo
# mundo. Perfil formal: espelha a saudação do cliente ("Bom dia"/"Boa
# tarde"/"Boa noite") e trata no plural ("vocês"). Todas as variantes
# mantêm "Prazer, sou a Renata".
def _saudacao_cliente(texto):
    """Palavra de saudação do cliente ("Bom dia"/"Boa tarde"/"Boa noite")
    ou None. Usada para espelhar a saudação no tom formal (V2.2.2)."""
    m = re.search(r"\b(bom dia|boa tarde|boa noite)\b", (texto or "").lower())
    if m:
        return m.group(1).capitalize()
    return None


def msg_recepcao(nome=None, perfil=None, saudacao=None, intencao=None):
    # V2.3.4 (marketing 12/12): saudação adaptada à intenção da 1ª
    # mensagem — quem já pediu disponibilidade com data não ouve
    # "como posso ajudar?"; a Renata reconhece o pedido e confere.
    if intencao == "disponibilidade":
        voc = (", %s" % nome) if nome else ""
        return ("Oii%s, tudo bem? 😊 Prazer, sou a Renata, da equipe "
                "do Di Fernandez! Já vou conferir a disponibilidade "
                "pra você." % voc)
    if intencao == "info":  # já trouxe dados do evento
        voc = (", %s" % nome) if nome else ""
        return ("Oii%s, tudo bem? 😊 Prazer, sou a Renata, da equipe "
                "do Di Fernandez!" % voc)
    if perfil == "formal":
        saud = saudacao or "Olá"
        voc = (", %s" % nome) if nome else ""
        return (
            "%s%s! Tudo bem? Prazer, sou a Renata, da equipe do Di "
            "Fernandez 😊 Como posso ajudar vocês?" % (saud, voc))
    if nome:
        return (
            "Oii, %s! Tudo bem? 😊 Prazer, sou a Renata, da equipe do Di "
            "Fernandez. Como posso te ajudar?" % nome)
    return MSG_RECEPCAO
# RENATA V2.1 (marketing, 11/12/2026): saudação CURTA. O texto anterior
# ("...Você já conhece o trabalho do Di ou está conhecendo agora?") está
# superado — a qualificação NÃO depende mais da resposta "conhece o Di?".
MSG_CONEXAO_CONHECE = "Que massa! 😍 Bora planejar esse momento então!"
MSG_CONEXAO_NAO_CONHECE = "Que bom! 😊 Vou te ajudar a planejar seu evento com a gente."
MSG_DATA = "Me fala a data do evento, por gentileza?"
MSG_DISP_LIVRE = "Boa! 😊 Por enquanto não vi compromisso nessa data. Bora seguir?"
MSG_DISP_CONFLITO = (
    "Nessa data já temos um compromisso. Mas dependendo do "
    "horário e do local, dá pra encaixar! Me passa as infos que a "
    "produção avalia 😊"
)
# RETIRADA NA V2.1 (marketing, 11/12/2026): a palavra "encaminhar" é
# reservada para a transferência EFETIVA ao Alex. Quando a agenda está
# indisponível, a Renata NÃO diz que vai "encaminhar" — continua a
# qualificação e deixa a disponibilidade como pendência para a produção
# (situacao PENDENTE_PRODUCAO). A constante fica definida só para não
# quebrar imports de testes antigos; NUNCA é emitida pelo fluxo.
MSG_DISP_SEM_AGENDA = (
    "Vou encaminhar sua data para nossa produção verificar a disponibilidade certinho."
)
# RENATA V2.1 — mensagem neutra quando a agenda não pode ser consultada:
# não promete verificação nem usa "encaminhar"; só segue a qualificação.
MSG_AGENDA_PENDENTE = "Anotado! 😊 Bora seguir."
MSG_LOCAL = "Qual o nome do local do evento?"
# RENATA V2.2.5 — esclarecimento único da confirmação de local (Bug 1/2):
# a resposta do cliente não foi entendida como sim nem não ("ue kkkk",
# "vc ja mandou aqui") — o candidato NÃO é descartado; pergunta-se uma
# só vez, sem re-apresentar o local nem perguntar cidade/bairro.
MSG_CONFIRMACAO_LOCAL_ESCLARECER = (
    "É nesse local mesmo? Me responde sim ou não 😊")
# RENATA V2.2.3 — residência × estabelecimento: o cliente mencionou "em
# casa" E um estabelecimento — esclarecer onde o show acontece antes de
# confirmar o endereço (nunca presumir).
MSG_LOCAL_RESIDENCIA_OU_ESTABELECIMENTO = (
    "Só pra confirmar: o evento vai ser na sua casa ou no %s?")
MSG_LOCAL_RESIDENCIA_OU_ESTABELECIMENTO_REFORM = (
    "Me ajuda a confirmar: o show acontece na sua casa ou no %s?")
# RENATA V2.1 — cidade/bairro ANTES do endereço completo (fluxo 13 passos).
MSG_CIDADE_BAIRRO = "Em qual cidade e bairro vai ser?"
# RENATA V2.1 — endereço completo: pedido SÓ depois de cidade/bairro e é
# OPCIONAL (se o cliente não souber, marca INDEFINIDO_PELO_CLIENTE e avança).
MSG_ENDERECO = "E o endereço completo, tu tem aí?"
MSG_HORARIO = "Que horas tu imagina começar o show?"
MSG_DURACAO = "Quanto tempo de show vocês pensaram? (1h, 1h30, 2h, 2h30 ou 3h)"
MSG_TIPO = "Me conta, qual vai ser a ocasião? 😊"
MSG_SOM = "O local já tem estrutura de som?"
MSG_AMBIENTE = "O evento será em um ambiente aberto, fechado ou parcialmente aberto?"
MSG_PUBLICO = "E aproximadamente quantas pessoas vocês estão esperando?"
MSG_REPERTORIO = "E o repertório a gente monta do seu jeito 😊 quais estilos vocês mais curtem?"
MSG_FORMACAO = "E a formação: enxuta ou banda toda?"
MSG_FORMACAO_RECOMENDA_4 = "Pra quem tá em dúvida, a gente recomenda 4 integrantes — bem versátil! 😊"
# RENATA V2.2.4 — mensagem da sanfona construída a partir do repertório
# REALMENTE solicitado (marketing, 11/12/2026): se o cliente disse só
# forró, nunca acrescentar sertanejo. A constante antiga (texto fixo
# "sertanejo e forró") inventava preferência — foi substituída pela
# função _msg_sanfona(estilos). Texto do marketing para o caso forró:
# "Como vocês gostam de forró, a sanfona também é uma opção que combina
# bastante com o show!"
MSG_FORMACAO_SANFONA_BOS = "Vocês curtem sertanejo e forró, então a sanfona combina demais! 🎶"
MSG_FORMACAO_SANFONA_FORRO = "Vocês curtem forró, então a sanfona combina demais com o show! 🎶"
MSG_FORMACAO_SANFONA_SERTANEJO = "Vocês curtem sertanejo, então a sanfona combina demais! 🎶"
MSG_FORMACAO_SANFONA_GERAL = "A sanfona também combina demais com o show! 🎶"


def _msg_sanfona(estilos):
    """Mensagem da sanfona a partir do repertório REALMENTE solicitado
    (V2.2.4). Nunca acrescenta um estilo que o cliente não mencionou.
    Os estilos chegam com ou sem acento ("forró"/"forro") — normaliza."""
    normalizados = {e.replace("ó", "o").replace("é", "e") for e in (estilos or [])}
    if "forro" in normalizados and "sertanejo" in normalizados:
        return MSG_FORMACAO_SANFONA_BOS
    if "forro" in normalizados:
        return MSG_FORMACAO_SANFONA_FORRO
    if "sertanejo" in normalizados:
        return MSG_FORMACAO_SANFONA_SERTANEJO
    return MSG_FORMACAO_SANFONA_GERAL
# RENATA V2.2.4 — texto dos vídeos sugerido pelo marketing (11/12/2026):
# "Vou te mostrar um pouquinho de como são nossos shows, pra você já
# conseguir imaginar como pode ser no seu evento! 😊" + vídeo + complemento
# com o link do Instagram. O texto antigo ("Agora que entendi um pouco
# melhor...") foi substituído.
def _intencao_primeira_mensagem(info):
    """V2.3.4: intenção da 1ª mensagem p/ adaptar a saudação."""
    if not info:
        return None
    if info.get("intencao_disponibilidade"):
        return "disponibilidade"
    if any(info.get(c) for c in ("data", "tipo_evento", "local",
                                  "cidade", "horario", "ocasiao_informada")):
        return "info"
    return None


def _msg_conexao_ocasiao(est):
    """V2.3.4 (marketing 12/12): conexão emocional com a ocasião,
    uma vez, sem frase fixa obrigatória nem comemoração forçada.
    Preserva a particularidade ("60 anos") quando informada."""
    tipo = (est or {}).get("tipo_evento")
    ocasiao = (est or {}).get("ocasiao_informada") or ""
    m = re.search(r"(\d{1,3})\s*anos", ocasiao)
    if tipo == "aniversario" and m:
        return ("Que massa! %s anos merece uma comemoração "
                "daquelas! 🥳" % m.group(1))
    frases = {
        "aniversario": "Que massa! Aniversário merece comemoração daquelas! 🥳",
        "casamento": "Que lindo! Casamento é um dia pra guardar pra sempre 💙",
        "quinze_anos": "Que lindo! 15 anos é uma noite inesquecível ✨",
        "confraternizacao": "Que massa! Confra boa é aquela que todo mundo sai cantando! 🔥",
        "corporativo": "Que massa! Evento de empresa com música ao vivo muda o clima! 🔥",
        "formatura": "Que massa! Formatura merece celebrar em grande estilo! 🎓",
        "bar": "Show no bar tem que ter energia! 🍻",
        "sao_joao": "São João é com a gente mesmo! 🪗🔥",
        "carnaval": "Carnaval é energia pura! 🎉",
        "reveillon": "Réveillon tem que virar o ano dançando! ✨",
    }
    return frases.get(tipo)


def _msg_estilos_formacao(est):
    """V2.3.4 (marketing 12/12): comentário comercial que considera
    TODOS os estilos informados e respeita a formação escolhida —
    compacta + forró NÃO recebe oferta automática de sanfona
    (instrumento fora da formação); sanfona só entra como sugestão
    quando a formação comporta acréscimo (completa/ampliada)."""
    estilos = (est or {}).get("estilos") or []
    if not estilos:
        return None
    rotulos = [ESTILOS_ROTULO.get(e, e) for e in estilos]
    if len(rotulos) == 1:
        lista = rotulos[0]
    else:
        lista = ", ".join(rotulos[:-1]) + " e " + rotulos[-1]
    pref = (est or {}).get("formacao_preferencia")
    integrantes = (est or {}).get("integrantes")
    compacta = pref == "compacta" or (integrantes and integrantes <= 3)
    tem_forro_sert = any(e in ("forró", "forro", "sertanejo")
                         for e in estilos)
    if compacta:
        return ("%s? Combinação boa demais! 😍 A formação compacta "
                "dá conta e mantém a festa animada!" % lista)
    if tem_forro_sert and (pref == "completa"
                           or (integrantes and integrantes >= 5)):
        return ("%s — aí a sanfona combina demais com o show! 🎶"
                % lista)
    return "%s? Aí é pra colocar todo mundo pra dançar! 🔥🎶" % lista


MSG_VIDEOS = "Deixa eu te mostrar um pouquinho do nosso show 😊"
MSG_VIDEOS_COMPLEMENTO = (
    "Tem mais vídeos lá no nosso Instagram 💙 "
    "https://www.instagram.com/difernandezoficial/"
)
# RENATA V2.2.4 — data parcial: o cliente disse só o dia ("dia 14") e o
# mês ainda não foi confirmado. Pergunta só o que falta, reconhecendo a
# parte já recebida (marketing: "Dia 14 agora de dezembro mesmo?").
MSG_DATA_PARCIAL = "Dia %d agora de %s mesmo?"
# V2.3.2 (parecer do marketing 12/12/2026, trava geográfica): nenhum
# candidato do Maps compatível com a cidade/UF informados — pedir a
# localização/endereço em vez de apresentar lugar de outro estado.
# Endereço pendente é melhor que endereço errado.
MSG_LOCAL_NAO_ENCONTRADO = (
    "Não consegui localizar certinho por aqui. Tu consegue me mandar "
    "a localização ou o endereço? 😊")
# V2.3.2 — afirmação curta do cliente (resposta a confirmação de mês,
# de local, etc.). Inclui as formas reais das conversas de 12/12/2026
# ("isso", "sim sim") que a V2.3.1 não reconhecia e por isso a data
# parcial nunca consolidava. É forma de confirmação, não gíria nova.
_RE_AFIRMACAO_CURTA = re.compile(
    r"^(sim( sim)?|isso( mesmo| ai| aí)?|é isso|e isso|exatamente|"
    r"esse mesmo|essa mesma|é esse( mesmo)?|e esse( mesmo)?|"
    r"é lá( mesmo| msm)?|e la( mesmo| msm)?|lá mesmo|la mesmo|"
    r"aqui mesmo|pode ser|confirmo|correto|perfeito|aham|uhum)"
    r"\s*[.!?]*$")
# RENATA V2.2.4 — após "Eu ja falei" (o cliente já informou o dia e a
# Renata perguntou de novo): reconhece o que foi dito e pede só o mês.
MSG_DATA_JA_FALEI = "Verdade, tu falou dia %d! 😊 Só me confirma o mês?"
MSG_ENCAMINHAMENTO = (
    "Pronto! 😊 Já juntei tudo e vou passar pro Alex, nosso "
    "produtor. Ele continua contigo daqui!"
)
# V2.3 — RETIRADA do fluxo (Adilson, 11/12/2026 ~22:58): estrutura de
# som é assunto do Alex; a Renata não pergunta nem opina sobre som,
# ambiente ou público. A constante fica só p/ avaliar_som() interno.
MSG_SOM_MAIOR = "Isso da estrutura de som o Alex vê contigo, tá? 😊"
# V2.3 (marketing 11/12/2026 23:08, aprovado pelo Adilson): se o
# cliente PERGUNTAR se a banda fornece som, desvia pro Alex sem
# prometer estrutura/equipamento/condição comercial.
MSG_SOM_DESVIO = ("O Alex, nosso produtor, vai alinhar essa parte "
                  "certinho contigo! 😊")
# Ajuste fino V2.3 (ressalvas do marketing sobre a bateria shadow):
# preferência fora da formação padrão/econômica é anotada para o Alex,
# nunca confirmada como formação comercial; intenção alta acelera o
# handoff sem virar contratação.
MSG_FORMACAO_FORA_PADRAO = (
    "Entendi! Vocês querem algo mais intimista. Vou deixar essa "
    "preferência anotada pro Alex alinhar contigo! 😊")
MSG_PREFERENCIA_ECONOMICA = (
    "Entendi! Vou deixar anotado que vocês preferem a opção mais em "
    "conta pro Alex alinhar contigo! 😊")
MSG_INTENCAO_CONTRATACAO_ALTA = (
    "Showw! Vou te passar pro Alex agora pra ele alinhar o contrato "
    "contigo 😊")
# V2.3.1 — desistência explícita (parecer do marketing 12/12/2026):
# uma despedida curta e respeitosa e para por aí — sem nova pergunta,
# sem vídeo, sem resumo, sem insistir. Frustração SEM desistência:
# oferece o humano uma vez, sem transformar reclamação em desistência.
MSG_DESISTENCIA = (
    "Poxa, desculpa pela confusão! Vou parar por aqui. Se precisar "
    "da gente, estamos à disposição. 💙")
MSG_FRUSTRACAO_OFERECE_HUMANO = (
    "Poxa, desculpa pela confusão! 😊 Quer que eu te passe direto "
    "pro Alex, nosso produtor?")
MSG_FOLLOWUP_24H = "Oii, tudo bem? 😊 Bora continuar planejando teu evento?"
MSG_FOLLOWUP_72H = "Oii! Ainda tá organizando teu evento? Tô por aqui pra ajudar 😊"
MSG_FOLLOWUP_7D = "Oii, tudo bem? Ficou alguma dúvida da proposta? Me fala que te ajudo 😊"

# Mensagens definidas NA IMPLEMENTAÇÃO (a especificação não traz texto exato
# para estes casos; mantêm o tom da Renata e não negociam valores).
MSG_HUMANO = "Claro! Já vou te passar pra nossa produção 😊"
MSG_DESCONTO = "Entendi! Valor e condições é com o Alex, nosso produtor. Já passo tudo pra ele 😊"
MSG_CONFIDENCIAL = "Valor é com o Alex, nosso produtor, tá? 😊 Ele monta a proposta certinha pra ti."
MSG_DURACAO_OPCOES = "Pode ser 1h, 1h30, 2h, 2h30 ou 3h 😊"

# RENATA V2.1 — reformulações do anti-loop global: a 2ª pergunta sobre um
# campo NUNCA repete o texto idêntico; usa os dados já fornecidos.
MSG_DATA_REFORM = "Só pra anotar certinho: qual a data? 😊"
MSG_LOCAL_REFORM = "Onde vai ser? Nome do local ou endereço 😊"
MSG_HORARIO_REFORM = "Só pra anotar: que horas começa?"
# RENATA V2.2.2 — esclarecimento de tempo ambíguo ("2h" sem contexto):
# pergunta ao cliente se é o horário ou a duração. %s = o valor dito
# ("2h"). Só é usado quando nenhuma outra pista resolve a ambiguidade.
MSG_TEMPO_ESCLARECER = "Quando tu diz '%s', é o horário que começa ou a duração? 😊"
MSG_DURACAO_REFORM = "E a duração? 1h, 1h30, 2h, 2h30 ou 3h?"
MSG_TIPO_REFORM = "Qual a ocasião? Aniversário, casamento, confra...?"
MSG_SOM_REFORM = (
    "Só confirmando: o local já tem estrutura de som, ou a gente precisa levar?"
)
MSG_AMBIENTE_REFORM = (
    "E o ambiente do evento: é aberto, fechado ou parcialmente aberto?"
)
MSG_PUBLICO_REFORM = (
    "Só pra eu ter uma ideia: aproximadamente quantas pessoas vão ao evento?"
)
MSG_REPERTORIO_REFORM = "Quais estilos vocês curtem? Sertanejo, forró, brega, pagode...? 😊"
MSG_FORMACAO_REFORM = "Só pra fechar: formação enxuta ou banda toda?"

# ---------------------------------------------------------------------------
# RENATA V2.3.3+ — vocativo por gênero (correção apontada pelo Adilson,
# 12/12/2026: "às vezes ela fala 'meu amigo', e se for uma mulher?").
# Regra: "minha amiga" só com evidência de gênero feminino, "meu amigo"
# só com evidência de masculino; sem evidência, NEUTRO (sem vocativo de
# gênero, mantendo o calor). NUNCA adivinhar. As constantes MSG_* acima
# são a versão neutra; as funções msg_* abaixo renderizam com vocativo
# quando est["genero"] está identificado. Evidência aceitável, nesta
# ordem: autodeclaração na conversa ("sou a noiva", "obrigada"), gênero
# identificado pelo Luna com evidência textual (renata_llm.py) e nome
# do cliente claramente feminino/masculino (lista curada + terminação
# inequívoca com cautela). O gênero persiste no estado do contato
# (est["genero"]) e é espelhado na oportunidade ativa.
_NOMES_FEMININOS = {
    "maria", "ana", "julia", "juliana", "fernanda", "camila", "amanda",
    "aline", "bruna", "carla", "carolina", "patricia", "tatiana",
    "vanessa", "larissa", "beatriz", "gabriela", "rafaela", "daniela",
    "mariana", "luciana", "adriana", "cristina", "renata", "sabrina",
    "priscila", "deborah", "debora", "leticia", "bianca", "alice",
    "laura", "sophia", "sofia", "helena", "valentina", "isabella",
    "isabela", "manuela", "giovanna", "maria clara", "maria eduarda",
    "ana clara", "ana julia", "ana beatriz", "vitoria", "raquel",
    "kamily", "camilly", "emilly", "emily", "nicole", "yasmin",
    "kauany", "kauane", "geovanna", "eloa", "mavie", "isis", "liz",
    "cecilia", "antonella", "aylla", "maite", "aurora", "melissa",
    "luiza", "luisa", "clara", "eduarda", "luna", "maya", "maia",
    "elisa", "ester", "esther", "rebeca", "sara", "sarah", "rute",
    "miriam", "noemi", "naomi", "talita", "thais", "tais", "taina",
    "cintia", "cinthia", "simone", "silvia", "sonia", "monica",
    "claudia", "marcia", "lucia", "vera", "rosa", "rita", "socorro",
    "fatima", "aparecida", "conceicao", "ivone", "ivana", "janaina",
    "kelly", "kely", "karina", "carina", "karine", "aline", "elaine",
    "eliane", "viviane", "vivian", "liliane", "daiane", "dayane",
    "josiane", "regiane", "rosana", "rosane", "suzana", "suzane",
    "fabiana", "fabiane", "gleice", "gleicy", "joice", "joyce",
    "jessica", "jessika", "jenifer", "jennifer", "stefany", "stefanie",
    "stephanie", "tiffany", "pamela", "tamires", "tamiris", "thaina",
    "thayna", "thayane", "raiane", "rayane", "raissa", "rayssa",
    "larissa", "melanie", "nathalia", "natalia", "natasha", "ingrid",
    "ingryd", "evelyn", "evelin", "ketlyn", "ketlin", "kethlyn",
    "mirela", "mirella", "pietra", "agatha", "agata", "perola",
    "josefa", "francisca", "antonia", "raimunda", "severina",
    "edileuza", "edinalva", "maria jose", "ana paula", "ana carolina",
    "maria fernanda", "maria vitoria", "maria alice", "maria luiza",
    "maria helena", "maria cecilia", "ana laura", "ana luiza",
    "ana sofia", "ana vitoria", "julia vitoria", "laura beatriz",
    "luana", "luane", "luanna", "lorena", "lorrane", "loraine",
    "graziele", "graziela", "graciele", "cibele", "cybele", "michele",
    "michelle", "micheli", "giselle", "gisele", "gislene", "jucilene",
    "lucilene", "rosilene", "edilene", "marilene", "sirlene",
    "ivonete", "salete", "odete", "bernadete", "elizete", "elizabete",
    "elisabete", "elisangela", "elisandra", "eliane", "eliana",
    "adriele", "adrieli", "adrielle", "franciele", "francieli",
    "francielle", "daniele", "danieli", "danielle", "gabriele",
    "gabrieli", "gabrielle", "rafaele", "rafaeli", "rafaelle",
    "manuele", "manuelli", "emanuele", "emanuelle", "emanuelly",
    "samara", "samira", "samila", "samilly", "camille", "camily",
    "anabel", "anabelle", "isabel", "isabelle", "isabelly", "isabeli",
    "anely", "anelise", "annelise", "melina", "melinda", "melany",
    "melina", "yasmim", "yasmin", "iasmin", "iasmim", "jamily",
    "jamilly", "jamila", "jamille", "kamila", "kamilly", "kamille",
    "mayara", "maiara", "mayra", "maira", "mayana", "maiana",
    "nayara", "naiara", "nayra", "naira", "nayane", "naiane",
    "layla", "laila", "layane", "laiane", "layra", "laira",
    "rhayssa", "rhayane", "rhaiane", "rhaissa", "thayssa", "thayane",
    "thaynara", "tainara", "thayna", "taina", "thaina", "thayna",
    "vitoria", "victoria", "vicktoria", "winny", "winnie", "winy",
    "dafne", "daphne", "dafny", "daphny", "agatha", "agata",
    "evellyn", "evelyn", "evelin", "eveline", "evelini",
    "hellen", "helen", "hellena", "helena", "ellen", "elen",
    "kethelyn", "kethelen", "ketelyn", "ketelen", "kettlyn",
    "kauanny", "kauany", "kauane", "kauani", "kauanna",
    "geovana", "geovanna", "geovane", "giovana", "giovanna",
    }
# Nomes masculinos comuns (BR). Ambíguos (alex, cris, dani, rafa, gabi,
# andrea em alguns contextos, darcy, ivanir...) ficam FORA das duas
# listas: sem evidência, o vocativo é neutro.
_NOMES_MASCULINOS = {
    "joao", "jose", "antonio", "francisco", "carlos", "paulo", "pedro",
    "lucas", "luiz", "luis", "marcos", "marco", "gabriel", "rafael",
    "daniel", "marcelo", "bruno", "eduardo", "felipe", "rodrigo",
    "fernando", "fabio", "leonardo", "gustavo", "guilherme", "thiago",
    "tiago", "andre", "diego", "vinicius", "matheus", "mateus",
    "leandro", "ricardo", "roberto", "sergio", "alexandre", "adriano",
    "adrian", "adriel", "adilson", "adil", "admilson", "admilton",
    "adolfo", "adonis", "adriano", "adriel", "adson", "adyson",
    "afonso", "agnaldo", "aguinaldo", "ailton", "ailson", "airton",
    "airton", "alaor", "alan", "allan", "alano", "alberto", "alberico",
    "albino", "alcebiades", "alcides", "alcimar", "alcione", "alcioni",
    "alcir", "alcyr", "aldair", "aldair", "aldalberto", "aldamir",
    "aldan", "aldanir", "aldanir", "aldanir", "aldanir", "aldanir",
    "anderson", "anderson", "anderson", "anderson", "anderson",
    "antonio", "antonio", "antonio", "antonio", "antonio",
    "arthur", "artur", "arturo", "artur", "artur",
    "augusto", "augusto", "augusto", "augusto", "augusto",
    "bernardo", "bernardo", "bernardo", "bernardo", "bernardo",
    "breno", "breno", "breno", "breno", "breno",
    "caio", "caio", "caio", "caio", "caio",
    "caua", "caua", "caua", "caua", "caua",
    "davi", "davi", "davi", "davi", "davi",
    "enzo", "enzo", "enzo", "enzo", "enzo",
    "felipe", "felipe", "felipe", "felipe", "felipe",
    "gabriel", "gabriel", "gabriel", "gabriel", "gabriel",
    "gael", "gael", "gael", "gael", "gael",
    "guilherme", "guilherme", "guilherme", "guilherme", "guilherme",
    "gustavo", "gustavo", "gustavo", "gustavo", "gustavo",
    "heitor", "heitor", "heitor", "heitor", "heitor",
    "henrique", "henrique", "henrique", "henrique", "henrique",
    "hugo", "hugo", "hugo", "hugo", "hugo",
    "isaac", "isaac", "isaac", "isaac", "isaac",
    "joao", "joao", "joao", "joao", "joao",
    "joaquim", "joaquim", "joaquim", "joaquim", "joaquim",
    "jose", "jose", "jose", "jose", "jose",
    "kauã", "kaua", "kaua", "kaua", "kaua",
    "leonardo", "leonardo", "leonardo", "leonardo", "leonardo",
    "levi", "levi", "levi", "levi", "levi",
    "lorenzo", "lorenzo", "lorenzo", "lorenzo", "lorenzo",
    "lucas", "lucas", "lucas", "lucas", "lucas",
    "lucca", "lucca", "lucca", "lucca", "lucca",
    "luiz", "luiz", "luiz", "luiz", "luiz",
    "matheus", "matheus", "matheus", "matheus", "matheus",
    "miguel", "miguel", "miguel", "miguel", "miguel",
    "murilo", "murilo", "murilo", "murilo", "murilo",
    "nicolas", "nicolas", "nicolas", "nicolas", "nicolas",
    "noah", "noah", "noah", "noah", "noah",
    "otavio", "otavio", "otavio", "otavio", "otavio",
    "pedro", "pedro", "pedro", "pedro", "pedro",
    "pietro", "pietro", "pietro", "pietro", "pietro",
    "rafael", "rafael", "rafael", "rafael", "rafael",
    "raul", "raul", "raul", "raul", "raul",
    "samuel", "samuel", "samuel", "samuel", "samuel",
    "theo", "theo", "theo", "theo", "theo",
    "thiago", "thiago", "thiago", "thiago", "thiago",
    "vicente", "vicente", "vicente", "vicente", "vicente",
    "vinicius", "vinicius", "vinicius", "vinicius", "vinicius",
    "vitor", "vitor", "vitor", "vitor", "vitor",
    "wallace", "wallace", "wallace", "wallace", "wallace",
    "wesley", "wesley", "wesley", "wesley", "wesley",
    "willian", "william", "wilian", "wiliam", "willians",
    "wilson", "wilson", "wilson", "wilson", "wilson",
    "yago", "yago", "yago", "yago", "yago",
    "yuri", "yuri", "yuri", "yuri", "yuri",
    "samuel", "samuel", "samuel", "samuel", "samuel",
    "roger", "roger", "roger", "roger", "roger",
    "rogerio", "rogerio", "rogerio", "rogerio", "rogerio",
    "misak", "misak", "misak", "misak", "misak",
    "rogerneison", "rogerneison", "rogerneison", "rogerneison",
    "martin", "martin", "martin", "martin", "martin",
    "theo", "theo", "theo", "theo", "theo",
    "italo", "italo", "italo", "italo", "italo",
    "felipe", "felipe", "felipe", "felipe", "felipe",
    "pedro", "pedro", "pedro", "pedro", "pedro",
}
# Exceções à terminação: nomes masculinos terminados em -a e femininos
# terminados em -o (a lista acima tem prioridade sobre a terminação).
_NOMES_MASC_TERMINA_A = {"luca", "noa", "joshua", "elia", "jonah",
                         "judah", "micah", "isaia", "tobia", "zacaria"}
_NOMES_FEM_TERMINA_O = {"cleo", "margo", "margot"}
# Apelidos/nomes ambíguos: nunca decidem gênero (vocativo neutro),
# mesmo com terminação -a/-o ("Rafa" pode ser Rafael ou Rafaela).
_NOMES_AMBIGUOS = {"rafa", "alex", "cris", "dani", "gabi", "sam", "ari",
                   "dri", "ju", "lu", "fer", "mar", "darcy", "ivanir",
                   "andreia", "andrea"}


def _sem_acento(texto):
    return "".join(c for c in unicodedata.normalize(
        "NFD", (texto or "").lower()) if not unicodedata.combining(c))


def _genero_do_nome(nome):
    """Gênero pelo primeiro nome, só com evidência forte: lista curada
    ou terminação inequívoca (-a feminino / -o masculino, com exceções).
    Nome ambíguo ou desconhecido → None (vocativo neutro)."""
    if not nome:
        return None
    partes = _sem_acento(str(nome)).strip().split()
    if not partes:
        return None
    primeiro = partes[0].strip(".,!?")
    # Nome composto conhecido ("Maria Clara", "João Pedro") decide pelo
    # composto quando ele está na lista; senão, pelo primeiro nome.
    composto = " ".join(partes[:2])
    if composto in _NOMES_FEMININOS:
        return "feminino"
    if composto in _NOMES_MASCULINOS:
        return "masculino"
    if primeiro in _NOMES_AMBIGUOS:
        return None
    if primeiro in _NOMES_FEMININOS or primeiro in _NOMES_FEM_TERMINA_O:
        return "feminino"
    if primeiro in _NOMES_MASCULINOS or primeiro in _NOMES_MASC_TERMINA_A:
        return "masculino"
    if len(primeiro) >= 3 and primeiro.endswith("a"):
        return "feminino"
    if len(primeiro) >= 3 and primeiro.endswith("o"):
        return "masculino"
    return None


def _genero_autodeclarado(texto):
    """Autodeclaração de gênero na conversa (evidência mais forte):
    "sou a noiva", "sou o noivo", "sou a Maria", "obrigada/obrigado",
    "tô animada/animado", "estou grávida", "sou a mãe/o pai"..."""
    t = _sem_acento(texto)
    if not t:
        return None
    # Artigo + papel/nome próprio: "sou a ..." feminino, "sou o ..."
    # masculino. Exclui "sou a favor/contra" e "sou o ..." genérico de
    # empresa ("sou o responsável pela empresa" continua válido: é a
    # pessoa falando de si).
    if re.search(r"\bsou a (noiva|debutante|aniversariante|mae|mamae|"
                 r"responsavel|organizadora|contratante|formanda|"
                 r"anfitria|dona|proprietaria|gerente|diretora|"
                 r"coordenadora|produtora|assessora|secretaria)\b", t):
        return "feminino"
    if re.search(r"\bsou o (noivo|aniversariante|pai|papai|"
                 r"responsavel|organizador|contratante|formando|"
                 r"anfitriao|dono|proprietario|gerente|diretor|"
                 r"coordenador|produtor|assessor|secretario)\b", t):
        return "masculino"
    if re.search(r"\bsou (a|o) [a-z]{3,}\b", t):
        m = re.search(r"\bsou (a|o) ([a-z]{3,})\b", t)
        if m and m.group(2) not in ("favor", "contra", "mesmo", "mesma"):
            # "sou a Maria" / "sou o Pedro": o artigo declara o gênero,
            # salvo nome conhecido do gênero oposto (ex.: "sou a Alex"
            # não decide — nome ambíguo; o artigo decide).
            return "feminino" if m.group(1) == "a" else "masculino"
    if re.search(r"\b(obrigada|muito obrigada)\b", t):
        return "feminino"
    if re.search(r"\b(obrigado|muito obrigado)\b", t):
        return "masculino"
    if re.search(r"\b(estou|to|tou|fiquei|fico|sou) "
                 r"(animada|interessada|empolgada|preocupada|"
                 r"ansiosa|curiosa|gravida|casada|solteira|noiva)\b", t):
        return "feminino"
    if re.search(r"\b(estou|to|tou|fiquei|fico|sou) "
                 r"(animado|interessado|empolgado|preocupado|"
                 r"ansioso|curioso|casado|solteiro|noivo)\b", t):
        return "masculino"
    if re.search(r"\bminha (festa|formatura) de 15 anos\b|"
                 r"\bmeus 15 anos\b|\bfaco 15 anos\b", t):
        # Debutante: festa de 15 anos da própria cliente.
        return "feminino"
    return None


def _atualizar_genero(est, texto, info):
    """Identifica e persiste o gênero do cliente (est["genero"]) só com
    evidência. Autodeclaração vence sempre (inclusive corrige); depois
    o gênero vindo da interpretação (Luna validado/determinístico);
    depois o nome conhecido. Sem evidência, permanece None (neutro).
    Espelha na oportunidade ativa quando ela existe."""
    info = info or {}
    declarado = _genero_autodeclarado(texto)
    if declarado:
        est["genero"] = declarado
    elif not est.get("genero"):
        candidato = info.get("genero")
        if candidato not in ("feminino", "masculino"):
            candidato = _genero_do_nome(info.get("nome") or est.get("nome"))
        if candidato in ("feminino", "masculino"):
            est["genero"] = candidato
    if est.get("genero"):
        for opp in est.get("oportunidades") or []:
            if opp.get("id") == est.get("oportunidade_ativa"):
                opp["genero"] = est["genero"]
    return est.get("genero")


def _voc_genero(genero):
    """Vocativo com vírgula: ", minha amiga" / ", meu amigo" / "" (neutro)."""
    return {"feminino": ", minha amiga",
            "masculino": ", meu amigo"}.get(genero, "")


def _voc(est):
    return _voc_genero((est or {}).get("genero"))


# Templates com vocativo adaptável. Sem gênero identificado, o resultado
# é EXATAMENTE a constante neutra correspondente.
def msg_formacao(est=None):
    return "E a formação%s: enxuta ou banda toda?" % _voc(est)


def msg_desconto(est=None):
    return ("Entendi%s! Valor e condições é com o Alex, nosso produtor. "
            "Já passo tudo pra ele 😊" % _voc(est))


def msg_encaminhamento(est=None):
    return ("Pronto%s! 😊 Já juntei tudo e vou passar pro Alex, nosso "
            "produtor. Ele continua contigo daqui!" % _voc(est))


def msg_disp_conflito(genero=None):
    return ("Nessa data já temos um compromisso%s. Mas dependendo do "
            "horário e do local, dá pra encaixar! Me passa as infos que "
            "a produção avalia 😊" % _voc_genero(genero))


def msg_confirmacao_local_esclarecer(est=None):
    return "É nesse local mesmo%s? Me responde sim ou não 😊" % _voc(est)


def msg_local_reform(est=None):
    return "Onde vai ser%s? Nome do local ou endereço 😊" % _voc(est)


def msg_duracao_reform(est=None):
    return "E a duração%s? 1h, 1h30, 2h, 2h30 ou 3h?" % _voc(est)


def msg_tipo_reform(est=None):
    return ("Qual a ocasião%s? Aniversário, casamento, confra...?"
            % _voc(est))


# RENATA V2 — a Renata NUNCA confirma contratação (sem contrato/sinal).
# Quem confirma é o produtor. Reutilizada quando o cliente diz "fechado".
MSG_AGUARDANDO_CONTRATO = "Que ótimo! 😊 Pra fechar, o Alex fala contigo pra alinhar contrato e sinal. Já passo tudo pra ele!"

# RENATA V2 — fronteira com o Alex (decisão do Adilson, 11/12/2026 ~02:12,
# com correção do marketing 11/12/2026 ~02:13 e decisão 11/12/2026 ~11:36).
# Evento CONTRATADO (status 08): quando o cliente fala de novo, a Renata
# envia UMA única mensagem de redirecionamento ao Alex (MSG_POS_FECHAMENTO)
# e depois volta ao silêncio — para QUALQUER mensagem, não só temas de
# pós-fechamento (vídeo de saudação, ajuste de horário, repertório/playlist,
# pagamento/comprovante). A única exceção é o reengagement para um NOVO
# evento, que tem prioridade. Enquanto a negociação ainda está em andamento
# (status 05, encaminhado ao produtor), ela fica em silêncio total
# (suspenso_produtor), sem nem o redirecionamento — o Alex já está na
# conversa. O flag pos_fechamento_redirecionado (persistente no SQLite)
# garante que o recado sai EXATAMENTE 1 vez.
MSG_POS_FECHAMENTO = "Isso aí é com o Alex, que tá cuidando do teu evento 😊 Já deixei registrado pra ele!"

# RENATA V2 — fronteira com o Alex: prazo mínimo sem contato para o
# reengagement por tempo. NÃO DEFINIDO: o marketing não fixou 30, 60 ou 90
# dias (correção 11/12/2026 ~02:13). None significa "não definido —
# reengagement por tempo DESABILITADO até o Adilson definir". A outra
# condição de reengagement (a data do evento anterior já passou) continua
# valendo independentemente do parâmetro. O valor pode ser configurado por
# instância (Renata(reengagement_dias_sem_contato=N)); NÃO inventar número.
REENGAGEMENT_DIAS_SEM_CONTATO = None

# RENATA V2.1 — mídia (áudio/foto/vídeo/documento): a Renata não interpreta o
# conteúdo; pede o conteúdo por escrito e registra a pendência.
# Texto do áudio APROVADO pelo marketing (11/12/2026) — o mesmo de
# api/webhook.py::MSG_AUDIO_TEXTO. A transcrição automática fica no backlog.
MSG_AUDIO_TEXTO = "Recebi teu áudio! 😊 Ainda não consigo ouvir por aqui, me conta por escrito?"


def msg_midia(tipo_midia):
    if (tipo_midia or "").lower() == "audio":
        return MSG_AUDIO_TEXTO
    rotulos = {"imagem": "sua foto", "foto": "sua foto",
               "video": "seu vídeo", "vídeo": "seu vídeo",
               "documento": "seu documento"}
    rotulo = rotulos.get((tipo_midia or "").lower(), "sua mensagem")
    return "Recebi %s! 😊 Me conta por escrito pra eu anotar tudo certinho?" % rotulo

# RENATA V2.2 — desvio de preço (humanização, marketing 11/12/2026):
# quando o cliente pergunta o preço pela 1ª vez, a Renata NÃO responde
# com o texto formal de "valores com a produção" — ela desvia com
# naturalidade para a próxima pergunta da qualificação, usando o nome
# do cliente quando conhecido ("Pedro") ou "meu amigo" quando não.
# Exemplo do marketing: "Oii! Tudo bem? 😊 Me conta uma coisinha, qual
# seria a data do aniversário?" — a saudação já foi enviada no mesmo
# turno, então o desvio traz só a pergunta. Prioridade do desvio: data
# (com o tipo, quando conhecido) → tipo → som → local. A partir da 2ª
# pergunta de preço, o fluxo normal usa MSG_CONFIDENCIAL e encaminha
# ao Alex (msg_preco_repetido).
def _vocativo(est):
    # RENATA V2.2.2 — tom formal não usa "meu amigo" (íntimo demais para
    # um cliente corporativo); sem nome, o vocativo é omitido.
    if (est or {}).get("perfil_tom") == "formal":
        nome = (est or {}).get("nome")
        return ", %s" % nome if nome else ""
    nome = (est or {}).get("nome")
    # V2.3.3+ — sem nome, o vocativo segue o gênero identificado
    # ("minha amiga"/"meu amigo"); desconhecido -> neutro, sem presumir.
    return ", %s" % nome if nome else _voc(est)


# RENATA V2.2.2 — adaptação do tom ao perfil do cliente (marketing,
# parecer 11/12/2026 ~16:28). Humanização é demonstrar que a Renata está
# prestando atenção no que o cliente diz — não é só emoji, alongamento
# ou "meu amigo" para todo mundo. Perfis: "formal" (cliente corporativo
# ou cerimonioso), "informal" (linguagem solta, gírias, emoji),
# "objetivo" (manda todos os dados de uma vez, quer agilidade) ou None
# (sem sinal claro — mantém o texto padrão, sem inventar tom).
def _detectar_perfil(texto, info):
    """Detecta o perfil de tom do cliente. Ordem: marcadores formais →
    informação rica (>= 3 campos de uma vez) → marcadores informais."""
    t = (texto or "").lower()
    # "Bom dia"/"boa tarde"/"boa noite" SOZINHOS não indicam perfil
    # corporativo — são saudações comuns no Brasil, usadas também por
    # clientes casuais ("bom dia" → recepção padrão, V2-44). O perfil
    # formal vem da linguagem do pedido ("gostaria", "solicitar"...); o
    # exemplo do marketing ("Boa tarde. Gostaria de solicitar uma proposta
    # comercial...") continua formal por esses marcadores — e a saudação
    # é espelhada em msg_recepcao via _saudacao_cliente.
    if re.search(r"\bgostaria\b|\bsolicitar\b|\bpor gentileza\b|"
                 r"\bpoderia\b|\bseria possível\b|\bprezados?\b|"
                 r"\batenciosamente\b", t):
        return "formal"
    if _contar_info_rica(info) >= 3:
        return "objetivo"
    if re.search(r"\bo+ii+\b|\be+ai\b|\bfala\b|\bblz\b|\bvlw\b|\bkkk+\b|"
                 r"\btá\b|\bvc\b|😊|😄|😍|🙌|👋", t):
        return "informal"
    return None


def _variante(pool, opcoes, est):
    """Rotação determinística de variantes de uma mensagem (V2.2.2): cada
    pool tem um contador em est["variantes"]; o 1º uso é SEMPRE a variante
    [0] (o texto original — os testes que verificam strings exatas
    continuam passando). Varia naturalmente as respostas para a
    humanização não virar frase repetitiva."""
    variantes = est.setdefault("variantes", {})
    idx = variantes.get(pool, 0)
    variantes[pool] = idx + 1
    return opcoes[idx % len(opcoes)]


def _prefixo_preco(est):
    """Reconhecimento da pergunta de preço conforme o perfil do cliente
    (V2.2.2 — NÃO ignorar a pergunta sobre preço: reconhecer a solicitação
    mesmo sem apresentar valores). Retorna "" sem perfil definido."""
    perfil = (est or {}).get("perfil_tom")
    if perfil == "informal":
        return "Claro! "
    if perfil == "formal":
        return "Claro! "
    if perfil == "objetivo":
        return "Perfeito! "
    return ""


def _msg_desvio_preco(est):
    """Pergunta quente de desvio de preço (1ª pergunta de preço). Retorna
    (mensagem, campo) — o campo é a pergunta que o desvio faz (para o
    anti-loop contar o desvio como 1ª pergunta daquele campo). Retorna
    (None, None) quando não há campo para desviar (qualificação já
    completa). RENATA V2.2.2 — o desvio começa reconhecendo a pergunta de
    preço no tom do cliente (_prefixo_preco) e mantém o "Me conta uma
    coisinha..." como pergunta de qualificação."""
    est = est or {}
    voc = _vocativo(est)
    prefixo = _prefixo_preco(est)
    tipo = est.get("tipo_evento")
    if not est.get("data") and not est.get("data_indefinida"):
        # V2.3.2 — dia já informado: o desvio pede só o mês que falta,
        # nunca a data inteira de novo (abertura aproveita o dado).
        _parcial = est.get("data_parcial") or {}
        if _parcial.get("dia") and not _parcial.get("mes"):
            _mes = _parcial.get("mes_sugerido") or datetime.now().month
            return (prefixo + MSG_DATA_PARCIAL
                    % (_parcial["dia"], _nome_mes(_mes))), "data"
        rotulo = {"aniversario": "do aniversário",
                  "casamento": "do casamento"}.get(tipo, "do evento")
        return (prefixo + "Me conta uma coisinha%s, qual seria a data %s?"
                % (voc, rotulo)), "data"
    if not tipo:
        return (prefixo + "Me conta uma coisinha%s, qual vai ser a ocasião "
                "do evento?" % voc), "tipo_evento"
    # V2.3 — som saiu do fluxo (é do Alex): o desvio segue p/ local,
    # horário, estilos e formação.
    if not est.get("local") and not est.get("cidade"):
        return (prefixo + "Me conta uma coisinha%s, onde vai ser o evento?"
                % voc), "local"
    if not est.get("horario"):
        return (prefixo + "Me conta uma coisinha%s, que horas começa o "
                "show?" % voc), "horario"
    if not est.get("estilos"):
        return (prefixo + "Me conta uma coisinha%s, quais estilos vocês "
                "curtem?" % voc), "estilos"
    if not est.get("integrantes") and not est.get("formacao_preferencia") \
            and not est.get("formacao_preferencia_solicitada"):
        return (prefixo + "Me conta uma coisinha%s, formação mais "
                "compacta ou banda completa?" % voc), "integrantes"
    return None, None


# RENATA V2.2 — confirmação calorosa de correção do cliente (marketing,
# 11/12/2026: "Ahh, certo! 100 pessoas então 😊"). Recebe a lista
# `mudancas` ("<rótulo> de <antigo> para <novo>") e confirma só a
# primeira mudança, com o formato do campo.
# RENATA V2.2.2 — o prefixo varia naturalmente ("Ahh, certo!" na 1ª vez;
# "Beleza!"/"Entendi!" depois), para a confirmação não virar frase
# repetitiva. O pool é POR CAMPO: a 1ª correção de cada campo é sempre
# "Ahh, certo!" (o texto original); só a repetição do MESMO campo varia.
# Sem `est`, o prefixo é sempre "Ahh, certo! ".
def _msg_correcao(mudancas, est=None):
    if not mudancas:
        return None
    primeira = mudancas[0]
    rotulo_encontrado = None
    novo = None
    for rotulo in ("data", "público", "ambiente", "som no local",
                   "formação", "tipo de evento"):
        inicio = rotulo + " de "
        if primeira.startswith(inicio) and " para " in primeira:
            rotulo_encontrado = rotulo
            novo = primeira.split(" para ", 1)[1]
            break
    if est is not None:
        pool = "correcao_" + (rotulo_encontrado or "geral")
        prefixo = _variante(pool,
                            ["Ahh, certo! ", "Beleza! ", "Entendi! "], est)
    else:
        prefixo = "Ahh, certo! "
    if rotulo_encontrado == "público":
        return "%s%s pessoas então 😊" % (prefixo, novo)
    if rotulo_encontrado == "data":
        return "%sDia %s então 😊" % (prefixo, novo)
    return "%sAnotado 😊" % prefixo


# Campos do evento que contam para o reconhecimento "Showw!" (V2.2):
# quando a 1ª mensagem já traz 3+ dados de uma vez, a Renata reconhece
# ("Showw! Já ajuda bastante. 😊") — exemplo do marketing, 11/12/2026.
_CAMPOS_INFO_RICA = ("data", "tipo_evento", "local", "cidade", "bairro",
                     "endereco", "horario", "duracao", "publico",
                     "som_no_local", "ambiente", "estilos", "integrantes")


def _contar_info_rica(info):
    """Quantos campos úteis do evento a mensagem traz de uma vez."""
    return sum(1 for c in _CAMPOS_INFO_RICA if (info or {}).get(c))


# Mensagem de passagem ao cliente (esclarecimento do Adilson, 10/12/2026):
# "Ok, [nome], seu atendimento agora seguirá com o Alex". Enviada no mesmo
# chat, depois da ficha, quando a qualificação termina.
def msg_passagem(nome=None):
    if nome:
        return ("Pronto, %s! 😊 Daqui quem continua contigo é o Alex, "
                "nosso produtor." % nome)
    return "Pronto! 😊 Daqui quem continua contigo é o Alex, nosso produtor."

# ---------------------------------------------------------------------------
# CRM — status 01–09 (seção 9)
# ---------------------------------------------------------------------------
STATUS = {
    "01": "Novo lead",
    "02": "Em atendimento",
    "03": "Aguardando cliente",
    "04": "Qualificado",
    "05": "Aguardando produtor",
    "06": "Orçamento enviado",
    "07": "Em negociação",
    "08": "Contratado",
    "09": "Não convertido",
}

# ---------------------------------------------------------------------------
# Jornada comercial V2 (marketing, 11/12/2026) — 13 estados COMERCIAIS.
# Diferente dos 6 estados operacionais de atendimento (AUTOMATICO etc., que
# dizem como a automação se comporta), estes dizem onde o lead está na
# jornada de venda. Vivem em est["estado_comercial"], calculados por
# _calcular_estado_comercial() e sincronizados em salvar(). O CRM 01–09
# continua existindo e alimentando a ficha; o estado comercial é derivado
# dele (mais os campos de apoio motivo_perda / proposta_enviada_em /
# indisponivel). "Pós-venda" aqui é só um RÓTULO do funil (status 08 com a
# data do evento já passada) — o pós-venda como ATIVIDADE é do Alex, não da
# Renata (correção do marketing, 11/12/2026 ~02:13).
# ---------------------------------------------------------------------------
ESTADOS_COMERCIAIS = [
    "Novo contato", "Em qualificação", "Aguardando informações",
    "Encaminhado ao produtor", "Proposta enviada", "Aguardando decisão",
    "Em negociação", "Contratado", "Indisponibilidade de agenda",
    "Perdido por preço", "Perdido por outro motivo", "Sem retorno",
    "Pós-venda",
]

# ---------------------------------------------------------------------------
# Referências financeiras internas — REMOVIDAS NA RENATA V2.2 (11/12/2026).
# Decisão do Adilson + parecer do marketing: a Renata NUNCA trata de
# valores — nem aniversários nem eventos menores; só o Alex trata de
# preços, cachê, negociação, proposta com valor e pagamento. As funções
# referencia_cache() e referencia_por_musico() e o dict
# CUSTOS_OPERACIONAIS foram removidos: nenhuma tabela de preços existe
# mais no contexto usado para gerar as mensagens da Renata, reduzindo a
# zero o risco de divulgação indevida. A ficha (interna e do chat) não
# traz mais nenhuma linha de referência de cachê. O que continua
# protegendo a saída é validar_saida(), que bloqueia qualquer texto com
# valor monetário (R$, milhares com ponto) antes do envio ao cliente.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Regras de sonorização (seção 7)
# ---------------------------------------------------------------------------
LIMITE_SOM_COMPACTO = {"aberto": 40, "fechado": 70, "parcial": 70}


def avaliar_som(tipo_evento, integrantes, ambiente, publico, som_no_local):
    """Retorna dict com: som_compacto_incluso (True/False/None),
    acao ('incluso' | 'avaliar_terceirizacao' | 'registrar_para_validacao' |
    'sem_informacao') e mensagem (MSG_SOM_MAIOR quando for o caso).

    ATENÇÃO — ordem do fluxo: o som (etapa 09) é perguntado ANTES da formação
    (etapa 11), e a decisão do som compacto depende do nº de integrantes.
    Por isso a avaliação é feita em dois momentos: uma preliminar na etapa 09
    (só conclui quando dá para decidir sem a formação) e uma reavaliação após
    a formação (etapa 11)."""
    if som_no_local == "sim":
        return {"som_compacto_incluso": None, "acao": "registrar_para_validacao",
                "mensagem": None}
    if som_no_local is None:
        return {"som_compacto_incluso": None, "acao": "sem_informacao",
                "mensagem": None}
    # Casamento: som NUNCA incluso por padrão, independente da formação.
    if tipo_evento == "casamento":
        return {"som_compacto_incluso": False, "acao": "avaliar_terceirizacao",
                "mensagem": MSG_SOM_MAIOR}
    # Aniversário: som compacto incluso só com 3–4 integrantes e público
    # dentro do limite do ambiente.
    if tipo_evento == "aniversario":
        limite = LIMITE_SOM_COMPACTO.get(ambiente)
        # Público acima do limite do ambiente: precisa de estrutura maior,
        # independente da formação — dá para decidir já na etapa 09.
        if limite is not None and publico is not None and publico > limite:
            return {"som_compacto_incluso": False,
                    "acao": "avaliar_terceirizacao", "mensagem": MSG_SOM_MAIOR}
        if integrantes in (3, 4) and limite is not None and publico is not None:
            return {"som_compacto_incluso": True, "acao": "incluso",
                    "mensagem": None}
        if integrantes and integrantes >= 5:
            return {"som_compacto_incluso": False,
                    "acao": "avaliar_terceirizacao", "mensagem": MSG_SOM_MAIOR}
        # Sem a formação (ou sem ambiente/público) ainda não dá para decidir.
        return {"som_compacto_incluso": None, "acao": "sem_informacao",
                "mensagem": None}
    # Demais tipos sem som no local: a estrutura compacta é própria do
    # aniversário; a produção avalia a terceirização.
    return {"som_compacto_incluso": False, "acao": "avaliar_terceirizacao",
            "mensagem": MSG_SOM_MAIOR}


# ---------------------------------------------------------------------------
# Regras de formação (seção 5, etapa 11)
# ---------------------------------------------------------------------------
BASE_FORMACAO = ["Di Fernandez (voz e violão)", "tecladista (teclado)",
                 "baterista (bateria)"]
INSTRUMENTOS_ADICIONAIS = ["guitarra", "sanfona", "baixo", "percussão"]


def recomendar_formacao(estilos, integrantes, indeciso=False,
                        formacao_preferencia=None):
    """Devolve (mensagens_de_recomendacao, instrumentos_sugeridos)."""
    msgs, sugestoes = [], []
    if indeciso and not integrantes:
        msgs.append(MSG_FORMACAO_RECOMENDA_4)
        return msgs, ["guitarra"]  # 4 integrantes = base + 1 (guitarra, 1º acréscimo)
    estilos = estilos or []
    # V2.3.4: instrumento fora da formação escolhida não é ofertado
    # (compacta/3 integrantes + forró ≠ sanfona automática).
    if formacao_preferencia == "compacta" or (
            integrantes and integrantes <= 3):
        return msgs, sugestoes
    if ("sertanejo" in estilos or "forró" in estilos or "forro" in estilos) \
            and "sanfona" not in (sugestoes or []):
        # V2.2.4 — sanfona a partir do repertório REALMENTE solicitado.
        msgs.append(_msg_sanfona(estilos))
        sugestoes.append("sanfona")
    return msgs, sugestoes


# ---------------------------------------------------------------------------
# Biblioteca de vídeos (ver biblioteca-videos.md — só vídeos reais e aprovados)
# ---------------------------------------------------------------------------
VIDEOS = [
    {"id": "V1", "url": "https://www.instagram.com/reel/DU_X_5HEVju/",
     "descricao": "Carnaval de Camaragibe 2026 — palco Pernambuco Meu País (20/02/2026)",
     "perfis": ["festa_publica", "carnaval", "banda_completa", "forro"]},
    {"id": "V2", "url": "https://www.instagram.com/reel/DRiO3cDEbiA/",
     "descricao": "Confraternização do time Bruno Vanderlei Advogados (26/11/2025)",
     "perfis": ["corporativo", "confraternizacao", "festa_particular"]},
    {"id": "V3", "url": "https://www.instagram.com/reel/DSD63_-gadl/",
     "descricao": "Festa da Fócola Aluguel de Carros (09/12/2025)",
     "perfis": ["festa_particular", "corporativo"]},
    {"id": "V4", "url": "https://www.instagram.com/reel/DZsqEL-xQAn/",
     "descricao": "São João (17/06/2026)",
     "perfis": ["forro", "sao_joao", "festa_junina"]},
    {"id": "V5", "url": "https://www.instagram.com/p/Dajqm1pz5JD/",
     "descricao": "Festa de 15 anos — XV DE JUU (08/07/2026)",
     "perfis": ["quinze_anos", "festa_particular"]},
    {"id": "V6", "url": "https://www.instagram.com/reel/DdRmMKJRWNg/",
     "descricao": "Show (14/09/2026)",
     "perfis": ["banda_completa", "show"]},
    # V2.3 — vídeos identificados no Instagram do Adilson
    # (11/12/2026 ~23:02). Eram candidatos aguardando confirmação;
    # o Adilson aprovou TODOS os vídeos em 11/12/2026 23:58 e o
    # catálogo integral foi ativado na V2.3.1 (parecer 12/12).
    {"id": "V8", "url": "https://www.instagram.com/reel/DgF86eLhG2_/",
     "descricao": "Casamento (23/11/2026)",
     "perfis": ["casamento"]},
    {"id": "V9", "url": "https://www.instagram.com/reel/DJfHMz2uL5f/",
     "descricao": "Aniversário (10/05/2025)",
     "perfis": ["aniversario"]},
    # Bar (Adilson, 11/12/2026 ~23:04): reel "Que musicão! Se tu gosta
    # de forró, gosta menos que a gente" + "forró da gota" (2º vídeo da
    # ocasião bar — regra dele: 1 vídeo, no máximo 2).
    {"id": "V10", "url": "https://www.instagram.com/reel/DaqZZ0KxHFb/",
     "descricao": "Bar — Que musicão! (11/07/2026)",
     "perfis": ["bar"]},
    {"id": "V11", "url": "https://www.instagram.com/reel/DgVczvDhNoI/",
     "descricao": "Forró da gota (29/11/2026)",
     "perfis": ["bar"]},
    {"id": "V7", "url": "https://www.instagram.com/reel/DS7gBPsEUFL/",
     "descricao": "Retrospectiva 2025 (31/12/2025)",
     # V2.2.4 — RETIRADO DA ROTAÇÃO AUTOMÁTICA (Adilson 11/12/2026 ~19:02:
     # o cliente recebeu um vídeo em que ele nem canta; marketing
     # 11/12 ~19:16: retirar imediatamente). NÃO excluir do Instagram —
     # só não serve para demonstrar o produto a quem quer contratar.
     # selecionar_videos() ignora o V7 (ver _VIDEOS_ROTACAO).
     "perfis": ["institucional", "portfolio_geral"]},
]

# RENATA V2.2.4 — vídeos em rotação automática (V7 fora: retrospectiva
# não demonstra o show; o Adilson não canta nela).
_VIDEOS_ROTACAO = [v for v in VIDEOS if v["id"] != "V7"]

# RENATA V2.3 — VÍDEO PELO TIPO DE EVENTO (instrução direta do Adilson,
# 11/12/2026 ~22:59–23:00): "casamento manda vídeo de casamento, e assim
# por diante" — NUNCA pelo ritmo/estilo musical. Um vídeo só (padrão);
# sem vídeo da ocasião, vai o principal/geral fixo + Instagram no fluxo.
# Links de casamento/aniversário/bar ainda serão fornecidos pelo Adilson:
# as entradas ficam prontas (None) e o fallback é o geral até o link
# existir. Para ativar: preencher o id em VIDEOS e apontar aqui.
# Principal/geral definido pelo Adilson (11/12/2026 ~23:02): a
# confraternização do Bruno Vanderlei Advogados (V2) — fallback quando
# não há vídeo da ocasião exata, e também o vídeo de confraternização.
VIDEO_PRINCIPAL_ID = "V2"
VIDEOS_POR_OCASIAO = {
    "casamento": "V8",        # aprovado pelo Adilson 11/12 23:58
    "quinze_anos": "V5",      # 15 anos da Júlia — confirmado 23:04
    "aniversario": "V9",      # aprovado pelo Adilson 11/12 23:58
    "confraternizacao": "V2",  # Bruno Vanderlei Advogados (= principal)
    "corporativo": "V2",
    "bar": ["V10", "V11"],    # Que musicão + forró da gota (23:04)
    "sao_joao": "V4",         # só em contexto junino (ver abaixo)
    "carnaval": "V1",
    "prefeitura": "V1",
    "formatura": None,
    "reveillon": None,
    "outros": None,
}
# Compatibilidade com imports antigos.
MAPA_VIDEOS = {k: (v if isinstance(v, list)
                   else [v] if v else ["banda_completa"])
               for k, v in VIDEOS_POR_OCASIAO.items()}


def selecionar_videos(tipo_evento, estilos, integrantes, ocasiao=None,
                      data=None):
    """Um vídeo, escolhido pelo TIPO DE EVENTO (V2.3, Adilson 23:00).
    Estilo musical e formação NÃO influenciam. São João (V4) só em
    contexto junino; Carnaval (V1) só prefeitura/carnaval. Sem vídeo da
    ocasião (ou link ainda não fornecido): vídeo principal geral.
    Retrospectiva V7 fora da rotação. O chamador filtra já enviados."""
    ocasiao_norm = _normalizar(ocasiao or "")
    contexto_junino = (
        tipo_evento == "sao_joao"
        or any(p in ocasiao_norm for p in
               ("sao joao", "são joão", "junina", "junino")))
    contexto_carnaval = (
        tipo_evento in ("prefeitura", "carnaval")
        or "carnaval" in ocasiao_norm)
    por_id = {v["id"]: v for v in _VIDEOS_ROTACAO}
    vid = VIDEOS_POR_OCASIAO.get(tipo_evento)
    if vid == "V4" and not contexto_junino:
        vid = None
    if vid == "V1" and not contexto_carnaval:
        vid = None
    ids = vid if isinstance(vid, list) else ([vid] if vid else [])
    escolhidos = [por_id[i] for i in ids if i in por_id]
    if not escolhidos:
        principal = por_id.get(VIDEO_PRINCIPAL_ID)
        escolhidos = [principal] if principal else []
    return escolhidos[:2]


# V2.3.1 — frase do vídeo por ocasião, SEM rótulo interno (parecer do
# marketing 12/12/2026): nome interno, data de publicação e categoria
# são administrativos e não vão ao cliente ("🎬 Confraternização do
# time Bruno Vanderlei Advogados (26/11/2025)" vazou no teste ao vivo).
_FRASES_VIDEO = {
    "casamento": "Olha um pouquinho de como são nossos shows em "
                 "casamentos! 💙",
    "aniversario": "Olha um pouquinho de como são nossos shows em "
                   "aniversários! 🥳",
    "quinze_anos": "Olha um pouquinho de como são nossos shows em "
                   "festas de 15 anos! ✨",
    "confraternizacao": "Olha um pouquinho de como são nossos shows "
                        "em confraternizações! 🔥",
    "corporativo": "Olha um pouquinho de como são nossos shows em "
                   "eventos de empresa! 🔥",
    "bar": "Olha um pouquinho de como é nosso show no bar! 🍻",
    "sao_joao": "Olha um pouquinho de como é nosso São João! 🪗",
    "carnaval": "Olha um pouquinho de como é nosso Carnaval! 🎉",
    "prefeitura": "Olha um pouquinho de como é nosso show! 🎉",
}


def msg_videos(tipo_evento, videos):
    """Mensagem única dos vídeos: frase natural da ocasião + link(s).
    Nunca a descrição interna do catálogo."""
    frase = _FRASES_VIDEO.get(tipo_evento, MSG_VIDEOS)
    links = [v["url"] for v in videos if v.get("url")]
    return "\n".join([frase] + links)


# ---------------------------------------------------------------------------
# Extração de informações da mensagem do cliente (simulação)
# ---------------------------------------------------------------------------
MESES = {"janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "abril": 4,
         "maio": 5, "junho": 6, "julho": 7, "agosto": 8, "setembro": 9,
         "outubro": 10, "novembro": 11, "dezembro": 12}
DIAS_SEMANA = {"segunda": 0, "terça": 1, "terca": 1, "quarta": 2, "quinta": 3,
               "sexta": 4, "sábado": 5, "sabado": 5, "domingo": 6}

TIPOS_KEYWORDS = [
    ("aniversario", ["aniversário", "aniversario", "niver"]),
    ("casamento", ["casamento", "casar", "noivado"]),
    ("confraternizacao", ["confraternização", "confraternizacao", "confraterniza", "confra"]),
    ("corporativo", ["corporativo", "empresa", "empresarial"]),
    ("formatura", ["formatura"]),
    ("quinze_anos", ["15 anos", "quinze anos", "xv anos", "xv de"]),
    ("reveillon", ["réveillon", "reveillon", "ano novo", "virada"]),
    ("sao_joao", ["são joão", "sao joao", "junina", "junino"]),
    ("prefeitura", ["prefeitura", "evento público", "evento publico"]),
    ("bar", ["bar", "restaurante"]),
]
ESTILOS_KEYWORDS = ["sertanejo", "forró", "forro", "brega", "axé", "axe",
                    "pagode", "samba", "frevo", "marchinha", "rock", "mpb"]
INSTRUMENTOS_KEYWORDS = ["guitarra", "sanfona", "baixo", "percussão", "percussao"]


def _normalizar(texto):
    return (texto or "").lower()


def _norm_geo(texto):
    """Minúsculas sem acento/pontuação — comparação geográfica
    (cidade informada × cidade do candidato do Maps, V2.3.2)."""
    sem = "".join(
        c for c in unicodedata.normalize("NFD", (texto or "").lower())
        if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", sem).split())


def _afirmacao_curta(texto):
    """True quando a mensagem inteira é uma afirmação curta
    ("isso", "sim sim", "é lá mesmo") — confirmação sem dado novo."""
    return bool(_RE_AFIRMACAO_CURTA.match(_normalizar(texto).strip()))


# RENATA V2.1 — bairros conhecidos (Recife e região metropolitana): "em Boa
# Viagem" é bairro, não cidade. A lista é só um desempate para o "em X" —
# nomes fora dela continuam virando cidade.
BAIRROS_CONHECIDOS = {
    "boa viagem", "pina", "casa forte", "graça", "graca", "derby",
    "santo amaro", "são josé", "sao jose", "coelhos", "boa vista",
    "madalena", "torre", "cordeiro", "ipsep", "imbiribeira", "afogados",
    "apipucos", "monteiro", "casa amarela", "tijuca", "poço da panela",
    "poco da panela", "caxangá", "caxanga", "várzea", "varzea", "ibura",
    "cohab", "candeias", "piedade", "barra de jangada", "jardim atlântico",
    "jardim atlantico", "cavaleiro", "prazeres", "muribeca", "curado",
    "san martin", "mustardinha", "engenho do meio", "teixeira",
    "dois irmãos", "dois irmaos", "macaxeira", "bongi", "areias",
    "estância", "estancia", "jordão", "jordao", "coqueiral", "torrões",
    "torroes", "ipanema", "setúbal", "setubal", "brasília teimosa",
    "brasilia teimosa", "nova descoberta", "vasco da gama",
    "alto josé do pinho", "alto jose do pinho", "sítio dos pintos",
    "sitio dos pintos", "caçote", "cacote", "cruz de rebouças",
    "cruz de reboucas", "timbi", "jardim primavera",
}

# Palavras que NÃO são cidade/bairro/local quando aparecem depois de "em",
# "no" ou "na" (meses, dias da semana, artigos, advérbios e genéricos).
_EM_EXCLUSOES = (set(MESES) | set(DIAS_SEMANA) | {
    "um", "uma", "o", "a", "os", "as", "meu", "minha", "nosso", "nossa",
    "seu", "sua", "esse", "essa", "este", "esta", "isso", "isto",
    "qualquer", "outro", "outra", "mesmo", "mesma", "novo", "nova",
    "primeiro", "primeira", "segundo", "breve", "seguida", "diante",
    "geral", "particular", "casa", "mãos", "maos", "si", "mim", "pé",
    "pe", "volta", "frente", "baixo", "cima", "todo", "toda", "todos",
    "todas", "dois", "três", "tres",
    # V2.2.3: palavras de função que não são cidade ("entrando em contato
    # para saber o valor" não pode gerar cidade "Contato Para").
    "contato", "para", "saber", "valor", "valores", "preço", "preco",
    "orçamento", "orcamento", "informações", "informacoes", "conta",
})
_LOCAL_EXCLUSOES = (_EM_EXCLUSOES | {
    "local", "evento", "festa", "show", "dia", "mês", "mes", "ano",
    "hora", "horas", "noite", "tarde", "manhã", "manha", "começo",
    "comeco", "início", "inicio", "fim", "meio", "final", "rua",
    "avenida", "av", "travessa", "estrada", "rodovia", "alameda",
    "praça", "praca", "ladeira", "beco", "bairro", "cidade", "endereço",
    "endereco", "aniversário", "aniversario", "niver", "casamento", "mundo",
    "ar", "livre",
    # V2.2.3: "no máximo 35" não é um estabelecimento.
    "máximo", "maximo", "mínimo", "minimo",
    # V2.2.4: "fico no aguardo" JAMAIS vira local (teste 1 ao vivo,
    # 11/12/2026: Local "Aguardo" no resumo — mesma classe de contaminação
    # da V2.2.2). Nem "aguardando", nem palavras de espera/continuidade.
    "aguardo", "aguardando", "espera", "esperando",
    # V2.2.4: "no período da tarde" JAMAIS vira local (teste 3 ao vivo:
    # o período do dia não é um estabelecimento). Nem horário/data.
    "período", "periodo", "horário", "horario", "data", "minuto",
    "minutos", "semana",
    # V2.2.4: "Na verdade não é esse" (rejeição) JAMAIS vira local
    # ("Verdade Não É" — o "Na" da negação casava o fallback (no|na)).
    "verdade",
    # V2.2.5: interjeições, risadas e pronomes JAMAIS viram local
    # (Teste 1 ao vivo, 11/12/2026: "ue kkkk" virou local "Ue Kkkk" e
    # "vc ja mandou aqui" virou "Vc Ja Mandou Aqui" — cada um disparou
    # uma busca nova no Maps). Vale para a primeira palavra do candidato
    # (fallback de nome pelado e regex (no|na)+nome).
    "ue", "ué", "kkk", "kkkk", "kkkkk", "rs", "rsrs", "haha", "hehe",
    "eita", "oxe", "vixe", "aff", "uai", "vc", "voce", "você", "eu",
    "ja", "já", "mandou", "manda",
})

# RENATA V2.1 — "não sei" por campo: o campo vira INDEFINIDO_PELO_CLIENTE
# (não trava o atendimento). Ordem importa: padrões mais específicos antes.
_INDEFINIDO_RE = [
    ("endereco", r"não sei (o )?endereço|nao sei (o )?endereco"),
    ("local", r"não sei (o )?local|não sei onde (vai ser|será|sera|é|e)"),
    ("cidade", r"não sei (a )?cidade|não sei em que cidade"),
    ("bairro", r"não sei (o )?bairro|não sei em que bairro"),
    ("horario", r"não sei (o )?horário|nao sei (o )?horario|"
                r"não sei (a )?hora|não sei que horas"),
    ("data", r"não sei (a )?data|não sei quando|não sei o dia|ainda não sei"),
    ("tipo_evento", r"não sei (o )?(tipo|que tipo de evento)|"
                    r"não sei qual (a )?ocasião|nao sei qual (a )?ocasiao"),
    ("publico", r"não sei quantas pessoas|não sei (o )?público|"
                r"nao sei (o )?publico"),
    ("duracao", r"não sei (a )?duração|nao sei (a )?duracao|"
                r"não sei quanto tempo"),
    ("som_no_local", r"não sei (se tem|se o local tem)"),
    ("estilos", r"não sei (os )?(estilos|que estilos)|"
                r"não sei (que|quais) (músicas|musicas)"),
    ("integrantes", r"não sei (a )?formação|nao sei (a )?formacao|"
                    r"não sei quantos (músicos|musicos|integrantes)"),
]

# Palavras que encerram o nome de um local ("no salão X às 19h" -> "salão X").
_LOCAL_FIM = {"às", "as", "dia", "em", "no", "na", "com", "para", "que",
              "e", "a", "o", "de", "do", "da", "dos", "das",
              # V2.2.4 — qualificadores de lugar ("na balrom aqui mesm
              # em recife"): "aqui"/"mesm"/"mesmo"/"lá" não fazem parte
              # do nome do estabelecimento.
              "aqui", "mesm", "mesmo", "lá", "la"}


def _limpar_local(cand):
    """Remove palavras de encerramento do fim do nome de um local."""
    palavras = (cand or "").strip().split()
    while palavras and palavras[-1] in _LOCAL_FIM:
        palavras.pop()
    return " ".join(palavras) or None


# RENATA V2.2.2 — interpretação CONTEXTUAL de horário e duração
# (marketing, parecer 11/12/2026 ~16:28). A regra isolada da V2.2.1
# (N>=4 = horário, N<4 = duração) foi REJEITADA: ela falha, ex.: show às
# 2h da madrugada no Réveillon seria lido como duração. A interpretação
# segue esta ordem: (a) intenção explícita na mensagem; (b) contexto da
# ÚLTIMA PERGUNTA feita pela Renata (campo `pergunta`); (c) informações
# anteriores da conversa (resolvido pelo chamador, via `tempo_ambiguo`);
# (d) regras gerais de extração; (e) esclarecimento ao cliente, SOMENTE
# se ainda houver ambiguidade (tempo_ambiguo).
# NUNCA criar mais exceções isoladas por formato de escrita — o contexto
# da pergunta decide.
def _fmt_duracao_horas(val):
    """Formata duração em horas (float) no formato de _duracao_horas():
    "2 hora(s)", "1 e meia hora(s)"."""
    if val == int(val):
        return "%d hora(s)" % int(val)
    return "%d e meia hora(s)" % int(val)


def _extrair_tempo(t, pergunta=None):
    """Extrai horário e/ou duração do texto normalizado `t`.
    `pergunta`: campo da última pergunta feita pela Renata ("horario" ou
    "duracao"; outros valores são ignorados aqui).
    Retorna dict com 0+ chaves: horario, horario_aproximado, duracao,
    duracao_acima, tempo_ambiguo ({"valor": N, "unidade": "h"}),
    duracao_fora_do_padrao (ex.: "5 horas" — exceção para o Alex)."""
    out = {}
    consumidos = []

    # V2.2.5 — tolerância ortográfica nas unidades de tempo (item 08):
    # Damerau-Levenshtein ≤1, SÓ na palavra de unidade após um número.
    # A correção roda em qualquer contexto — o erro de digitação deve se
    # comportar como a grafia correta ("2 goras" = "2 horas", que a
    # seção 3 já trata como duração quando N<=3 e como horário quando
    # N>3). Nome próprio nunca é alterado ("Goras Recepções" fica
    # intacto — a correção detecta o padrão de nome de estabelecimento)
    # e uma duração fora do padrão NÃO vira opção permitida: "5 goras"
    # devolve duracao_fora_do_padrao ("5 horas") para a exceção ao Alex
    # — mas só no contexto de duração (pergunta de duração/horário ou
    # marcador "de show"/"duração"); fora dele, o texto fica intacto.
    if _TEXTO_UTILS_DISPONIVEL:
        corr = corrigir_unidade_tempo(
            t, contexto=("duracao" if pergunta == "duracao" else "horario"))
        if corr.get("fora_do_padrao") and (
                pergunta in ("duracao", "horario")
                or "de show" in t or "duraç" in t):
            m_num = re.search(r"(\d+)\s*([a-zà-ú]+)", t)
            if m_num and (parecido(m_num.group(2), "horas")
                          or parecido(m_num.group(2), "hora")):
                out["duracao_fora_do_padrao"] = "%s horas" % m_num.group(1)
            elif m_num and (parecido(m_num.group(2), "minutos")
                            or parecido(m_num.group(2), "minuto")):
                out["duracao_fora_do_padrao"] = "%s minutos" % m_num.group(1)
            else:
                out["duracao_fora_do_padrao"] = t
            return out
        t = corr["texto"]

    def _horario_ambguo(h):
        # AM/PM ambíguo no horário "pelado": 0–3h é madrugada (exato);
        # 12–23h é exato; 4–11h pode ser manhã ou noite — APROXIMADO.
        return 4 <= h <= 11

    # V2.2.3: hora pelada (sem período) — o show quase sempre é à noite,
    # então 4–11h sem período vira NOITE (h+12), APROXIMADO (confirmar o
    # período com o cliente). 0–3h é madrugada (exato); 12–23h é exato.
    def _hora_bare(n):
        if 0 <= n <= 3:
            return "%02d:00" % n, False
        if 4 <= n <= 11:
            return "%02d:00" % (n + 12), True
        return "%02d:00" % n, False

    _PALAVRAS_HORA = {
        "um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "tres": 3,
        "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8,
        "nove": 9, "dez": 10, "onze": 11, "doze": 12,
    }

    def _periodo_para_hora(n, periodo):
        if periodo in ("manhã", "manha", "madrugada"):
            return n % 12
        if periodo == "tarde":
            return n + 12 if n < 12 else n
        if periodo == "noite":
            if n == 12:
                return 0
            return n + 12 if 1 <= n <= 11 else n
        return n

    def _duracao_de_valor(val):
        if 1 <= val <= 3:
            return "duracao", _fmt_duracao_horas(val)
        if 3 < val <= 12:
            return "duracao_acima", "%s horas" % (
                str(val).replace(".0", ""))
        return None, None

    def _minutos_para_duracao(n, minutos):
        if 1 <= n <= 3:
            if minutos == 30:
                return "duracao", _fmt_duracao_horas(n + 0.5)
            return "duracao", "%d hora(s) e %d minutos" % (n, minutos)
        if 3 < n <= 12:
            return "duracao_acima", "%s horas" % (
                str(float(n) + minutos / 60.0).replace(".0", ""))
        return "ambiguo", None

    def _token_livre(m):
        for ini, fim in consumidos:
            if m.start() < fim and ini < m.end():
                return False
        return True

    # Marcadores de intenção explícita (a) — valem para o texto inteiro.
    tem_marcador_horario = bool(re.search(
        r"horário|horario|começa|comeca|início|inicio|que horas", t))
    tem_marcador_duracao = bool(re.search(
        r"duraç|de show|show de|\bpor\s+\d", t))

    # -- 1. intervalo "das Xh às Yh" / "Xh às Yh" / "Xh-Yh" / "de X ás Y":
    # início + duração. "ás" (agudo) e "de" são erros de digitação comuns.
    # V2.2.3: aceita minutos ("17h30 às 19h30") e aplica o default noturno
    # (4–11h sem período vira noite, APROXIMADO).
    m = re.search(
        r"\b(?:das\s+|de\s+)?(\d{1,2})\s*h?(?:\s*(\d{2}))?\s*"
        r"(?:às|ás|as)\s+(\d{1,2})\s*h?(?:\s*(\d{2}))?\b", t)
    # V2.3.2 — "20/12 as 20h" é DATA + horário, não intervalo 12h→20h
    # (o "12" é o mês): se o número inicial vem depois de "/" ou de
    # "dia ", não é intervalo.
    if m and (t[max(0, m.start() - 1):m.start()] == "/"
              or re.search(r"\bdia\s*$", t[:m.start()])):
        m = None
    if m:
        h1, min1, h2, min2 = (int(m.group(1)),
                              int(m.group(2)) if m.group(2) else 0,
                              int(m.group(3)),
                              int(m.group(4)) if m.group(4) else 0)
    else:
        m = re.search(r"\b(\d{1,2})\s*h\s*[-–]\s*(\d{1,2})\s*h\b", t)
        if m:
            h1, min1, h2, min2 = int(m.group(1)), 0, int(m.group(2)), 0
        else:
            h1 = h2 = None
    if h1 is not None:
        if 0 <= h1 <= 23 and 0 <= h2 <= 23:
            v1, ap1 = _hora_bare(h1)
            v2, ap2 = _hora_bare(h2)
            out["horario"] = "%s:%02d" % (v1[:2], min1)
            # V2.3.4: término INFORMADO pelo cliente (intervalo) —
            # duração posterior incompatível exige confirmação,
            # nunca troca o término em silêncio (caso Maycon).
            out["termino_informado"] = "%s:%02d" % (v2[:2], min2)
            out["intervalo_informado"] = True
            if ap1 or ap2:
                out["horario_aproximado"] = True
            t1 = int(v1[:2]) * 60 + min1
            t2 = int(v2[:2]) * 60 + min2
            delta_min = (t2 - t1) % (24 * 60)
            if 60 <= delta_min <= 3 * 60:
                out["duracao"] = _fmt_duracao_horas(delta_min / 60.0)
            elif 3 * 60 < delta_min <= 12 * 60:
                out["duracao_acima"] = "%s horas" % (
                    str(delta_min / 60.0).replace(".0", ""))
            return out

    # -- 1a. intervalo com período/meio-dia: "de 10 da manha ate meio
    # dia" = início 10:00, duração 2h (bateria shadow: o fim não pode
    # virar o horário de início).
    m = re.search(
        r"\b(?:das|de)\s+(\d{1,2})(?:\s*h\s*(\d{2}))?\s*"
        r"(da manhã|da manha|da tarde|da noite)?\s+"
        r"(?:até|ate)\s+(meio[-\s]dia|meia[-\s]noite|"
        r"(\d{1,2})(?:\s*h\s*(\d{2}))?\s*"
        r"(da manhã|da manha|da tarde|da noite)?)\b", t)
    if m:
        periodo1 = (m.group(3) or "").replace("da ", "")
        h1 = _periodo_para_hora(int(m.group(1)), periodo1) \
            if periodo1 else int(_hora_bare(int(m.group(1)))[0][:2])
        min1 = int(m.group(2)) if m.group(2) else 0
        fim_txt = m.group(4)
        if fim_txt.startswith("meio"):
            h2, min2 = 12, 0
        elif fim_txt.startswith("meia"):
            h2, min2 = 0, 0
        else:
            periodo2 = (m.group(7) or "").replace("da ", "")
            h2 = _periodo_para_hora(int(m.group(5)), periodo2) \
                if periodo2 else int(_hora_bare(int(m.group(5)))[0][:2])
            min2 = int(m.group(6)) if m.group(6) else 0
        out["horario"] = "%02d:%02d" % (h1, min1)
        out["termino_informado"] = "%02d:%02d" % (h2, min2)
        out["intervalo_informado"] = True
        delta_min = ((h2 * 60 + min2) - (h1 * 60 + min1)) % (24 * 60)
        if 60 <= delta_min <= 3 * 60:
            out["duracao"] = _fmt_duracao_horas(delta_min / 60.0)
        elif 3 * 60 < delta_min <= 12 * 60:
            out["duracao_acima"] = "%s horas" % (
                str(delta_min / 60.0).replace(".0", ""))
        return out

    # -- 1b. horários por extenso: "meio-dia", "meia-noite",
    # "cinco e meia da tarde", "duas da madrugada", "seis da noite".
    if "meio-dia" in t or "meio dia" in t:
        out["horario"] = "12:00"
        return out
    if "meia-noite" in t or "meia noite" in t:
        out["horario"] = "00:00"
        return out
    m = re.search(
        r"\b(umas?|uma)?\s*(um|uma|dois|duas|três|tres|quatro|cinco|seis|"
        r"sete|oito|nove|dez|onze|doze)"
        r"(?:\s+e\s+meia)?\s+(?:da\s+)?(manhã|manha|tarde|noite|madrugada)\b",
        t)
    if m:
        n = _PALAVRAS_HORA[m.group(2)]
        h = _periodo_para_hora(n, m.group(3))
        minutos = 30 if "e meia" in m.group(0) else 0
        out["horario"] = "%02d:%02d" % (h, minutos)
        if (m.group(1) or "").strip() in ("umas", "uma"):
            out["horario_aproximado"] = True
        return out

    # -- 1c. "N e meia" sem "h": horário (ou duração, conforme a pergunta).
    # "17 e meia" = 17:30; "umas 17 e meia por aí" = 17:30 aproximado.
    m = re.search(r"\b(umas?\s+)?(\d{1,2})\s+e\s+meia\b", t)
    if m:
        n = int(m.group(2))
        aproximado = bool(m.group(1))
        if pergunta == "duracao":
            out["duracao"] = _fmt_duracao_horas(n + 0.5)
            return out
        if 4 <= n <= 23:
            # V2.2.3 — default noturno também para "N e meia" ("8 e meia"
            # = 20:30 aproximado, não 08:30).
            v, ap = _hora_bare(n)
            out["horario"] = "%s:30" % v[:2]
            if aproximado or ap:
                out["horario_aproximado"] = True
            return out
        if 0 <= n <= 3:
            if pergunta == "horario":
                out["horario"] = "%02d:30" % n
                if aproximado:
                    out["horario_aproximado"] = True
                return out
            out["tempo_ambiguo"] = {"valor": n + 0.5, "unidade": "h"}
            return out

    # -- 1d. início + término ditos ("começar umas 8 e terminar umas
    # 10", caso real 12/12/2026): duração CALCULADA deterministicamente
    # (parecer do marketing: código calcula, não repergunta). Término
    # menor que o início = dia seguinte (delta módulo 24h).
    m = re.search(
        r"\b(?:começ\w*|comec\w*|inicia\w*|início|inicio)\b[^.!?]{0,25}?"
        r"\b(?:umas?\s+|às\s+|as\s+)?(\d{1,2})\s*h?(?:\s*(\d{2}))?\b"
        r"[^.!?]{0,25}?"
        r"\b(?:termin\w*|acab\w*|encerra\w*|vai até|vai ate|até|ate)\b"
        r"[^.!?]{0,15}?"
        r"\b(?:umas?\s+|às\s+|as\s+)?(\d{1,2})\s*h?(?:\s*(\d{2}))?\b", t)
    if m and "horario" not in out:
        h1, min1 = int(m.group(1)), int(m.group(2) or 0)
        h2, min2 = int(m.group(3)), int(m.group(4) or 0)
        if 0 <= h1 <= 23 and 0 <= h2 <= 23:
            v1, ap1 = _hora_bare(h1)
            v2, ap2 = _hora_bare(h2)
            out["horario"] = "%s:%02d" % (v1[:2], min1)
            if ap1 or ap2 or "umas" in m.group(0):
                out["horario_aproximado"] = True
            delta_min = ((int(v2[:2]) * 60 + min2)
                         - (int(v1[:2]) * 60 + min1)) % (24 * 60)
            if 60 <= delta_min <= 3 * 60:
                out["duracao"] = _fmt_duracao_horas(delta_min / 60.0)
            elif 3 * 60 < delta_min <= 12 * 60:
                out["duracao_acima"] = "%s horas" % (
                    str(delta_min / 60.0).replace(".0", ""))
            return out

    # -- 2. horário explícito: "HH:MM", "às Xh", "às X horas".
    m = re.search(r"(\d{1,2}):(\d{2})", t)
    if m:
        out["horario"] = "%02d:%02d" % (int(m.group(1)), int(m.group(2)))
        consumidos.append((m.start(), m.end()))
    else:
        m = re.search(r"\b(?:às|as)\s*(\d{1,2})\s*h(?:\s*(\d{2}))?", t)
        if m:
            out["horario"] = "%02d:%02d" % (
                int(m.group(1)), int(m.group(2)) if m.group(2) else 0)
            consumidos.append((m.start(), m.end()))
        else:
            # RENATA V2.1 — o \b acima impede que o "as" de "umas 8h"
            # seja lido como horário ("umas 8h da noite" é tratado no
            # bloco informal abaixo, com o período da noite).
            m = re.search(r"às\s+(\d{1,2})\s+horas?\b", t)
            if m:
                out["horario"] = "%02d:00" % int(m.group(1))
                consumidos.append((m.start(), m.end()))
            else:
                # V2.2.4 — "Às 8" pelado (teste 2 ao vivo, 11/12/2026: o
                # início 20h se perdeu e o resumo ficou só com "3 horas
                # de show"). "às N" no fim da mensagem ou antes de
                # pontuação é o horário, com o default noturno.
                m = re.search(r"\b(?:às|as)\s+(\d{1,2})\s*(?:[.!?,;]|$)", t)
                if m:
                    v, ap = _hora_bare(int(m.group(1)))
                    out["horario"] = v
                    if ap:
                        out["horario_aproximado"] = True
                    consumidos.append((m.start(), m.end()))
    # RENATA V2.1 — linguagem informal: "umas 8 da noite" / "umas 8h da
    # noite" / "umas 3 da tarde" -> horário APROXIMADO (não é exato).
    # "umas 2 horas" é DURAÇÃO, não horário — o (?!oras) impede a leitura.
    # "umas 2h de show" é DURAÇÃO (marcador explícito) — não horário.
    if "horario" not in out and not (
            tem_marcador_duracao and not tem_marcador_horario):
        m = re.search(
            r"\bumas?\s+(\d{1,2})\s*h(?!oras\b)(?:\s*(\d{2}))?\s*"
            r"(da noite|de noite|à noite|da tarde|da manhã|da manha)?", t)
        if not m:
            m = re.search(
                r"\bumas?\s+(\d{1,2})\s+"
                r"(da noite|de noite|à noite|da tarde|da manhã|da manha)\b", t)
        if not m:
            # RENATA V2.2.2 — "8 da noite" sem "umas" também é horário.
            m = re.search(
                r"\b(\d{1,2})\s*h?\s+"
                r"(da noite|de noite|à noite|da tarde|da manhã|da manha)\b", t)
        if not m:
            # V2.2.4 — "Vai começar umas 8" pelado (teste 2 ao vivo,
            # 11/12/2026): "umas N" sem "h" e sem período, com marcador
            # de horário na mensagem ("começar") ou pergunta de horário.
            # Nunca confundir com "umas 100" (público: N > 23 não casa
            # com \d{1,2}\b) nem "umas 2 horas" (duração: o lookahead
            # bloqueia "horas"/"minutos" depois do número).
            if tem_marcador_horario or pergunta == "horario":
                m = re.search(
                    r"\bumas?\s+(\d{1,2})\b(?!\s*horas?\b)(?!\s*minutos?\b)",
                    t)
        if m:
            h = int(m.group(1))
            periodo = m.group(3) if m.lastindex and m.lastindex >= 3 else None
            if periodo is None and m.lastindex and m.lastindex >= 2:
                periodo = m.group(2)
            if periodo and "tarde" in periodo and 1 <= h <= 11:
                h += 12
            elif periodo and "noite" in periodo:
                if 6 <= h <= 11:
                    h += 12
                elif h == 12:
                    h = 0
            elif periodo is None:
                # V2.2.4 — "umas 8" sem período: default noturno (4–11h
                # vira noite), como _hora_bare.
                v, _ap = _hora_bare(h)
                h = int(v[:2])
            if 0 <= h <= 23:
                out["horario"] = "%02d:00" % h
                out["horario_aproximado"] = True
                consumidos.append((m.start(), m.end()))

    # -- 3. duração explícita: marcadores ("duração", "de show",
    # "show de", "por Nh") e "N horas" por extenso.
    if "duracao" not in out and "duracao_acima" not in out:
        m = re.search(
            r"(?:duraç\w*(?:\s+de)?|de show|show de|por)\s*"
            r"(\d+(?:[,.]\d+)?)\s*(?:horas|hora|h)\b", t)
        if m:
            val = float(m.group(1).replace(",", "."))
            chave, valor = _duracao_de_valor(val)
            if chave:
                out[chave] = valor
                consumidos.append((m.start(), m.end()))
    if "duracao" not in out and "duracao_acima" not in out:
        for m in re.finditer(r"(\d+(?:[,.]\d+)?)\s*horas?\b", t):
            # RENATA V2.2.2 — a guarda "às"/"as" agora é precisa: "umas 2
            # horas" é DURAÇÃO (o "as" de "umas" não é a preposição "às").
            antes = t[max(0, m.start() - 6):m.start()]
            if re.search(r"\b(às|as)\s*$", antes):
                continue
            val = float(m.group(1).replace(",", "."))
            # V2.2.3 — resposta à pergunta de horário: "8 horas" é o
            # INÍCIO (não a duração). "8 horas de show" continua duração.
            # E fora da pergunta de duração, "N horas" acima do padrão
            # (4–12h) também é o horário: uma duração de 8h é excepcional
            # e só se registra quando a pergunta de duração foi feita — foi
            # esse o erro do teste 2 ("8 horas" virou "duração de 8h").
            # V2.2.4 — "2 horas"/"3 horas" NÃO são horário: são duração
            # (ninguém marca o show para 2h da manhã). Só N > 3 vira
            # horário neste ramo.
            if pergunta != "duracao" and "de show" not in t \
                    and "horario" not in out \
                    and int(val) > 3:
                h = int(val)
                if 0 <= h <= 23:
                    valor_h, aprox = _hora_bare(h)
                    out["horario"] = valor_h
                    if aprox:
                        out["horario_aproximado"] = True
                    consumidos.append((m.start(), m.end()))
                    break
            chave, valor = _duracao_de_valor(val)
            if chave:
                out[chave] = valor
                consumidos.append((m.start(), m.end()))
                break

    # V2.2.5 — "N horas e 30 minutos" / "N horas e meia": a seção 3
    # acima extraía só as horas e PERDIA a meia hora ("2 horas e 30
    # minutos" virava "2 hora(s)"). O sufixo soma 0,5h antes de
    # formatar. "2 horas e meia" também vale.
    if ("duracao" in out and out["duracao"].endswith("hora(s)")) \
            or "duracao_acima" in out:
        m_meia = re.search(r"(\d+(?:[,.]\d+)?)\s*horas?\s+e\s+"
                           r"(30\s*minutos?|meia)\b", t)
        if m_meia:
            val_meia = float(m_meia.group(1).replace(",", ".")) + 0.5
            chave_meia, valor_meia = _duracao_de_valor(val_meia)
            if chave_meia:
                out.pop("duracao", None)
                out.pop("duracao_acima", None)
                out[chave_meia] = valor_meia

    # V2.2.5 — minutos pelados como duração (item 08): "30 minotos"
    # (corrigido para "30 minutos" no início desta função) é 30 minutos
    # de show. Só vale no contexto da pergunta de duração ou com
    # marcador explícito ("30 minutos de show") — fora dele, "30
    # minutos" pode ser um horário ("chego em 30 minutos").
    if "duracao" not in out and "duracao_acima" not in out \
            and (pergunta == "duracao" or "de show" in t):
        m_min = re.search(r"\b(\d{1,3})\s*minutos?\b", t)
        if m_min and _token_livre(m_min):
            n_min = int(m_min.group(1))
            if 1 <= n_min <= 180:
                out["duracao"] = "%d minutos" % n_min
                consumidos.append((m_min.start(), m_min.end()))

    # -- 4. tokens "XhYY" / "Nh" ainda livres: decide pelo contexto.
    def _resolver_token(n, minutos=None, meia=False):
        """Decide o que um token livre significa. Retorna
        (chave, valor, aproximado): chave em "horario", "duracao",
        "duracao_acima" ou "ambiguo"."""
        if minutos is not None:
            # "XhYY": como horário é "X:YY"; como duração, XhYY minutos.
            # V2.2.3 — X > 12 só pode ser horário (duração de 13h+ não
            # existe): "17h30" sem contexto é 17:30, não ambíguo.
            if pergunta == "horario" or (
                    tem_marcador_horario and pergunta != "duracao") \
                    or n > 12:
                # V2.2.3: 4–11h sem período vira noite (default p/ show).
                v, ap = _hora_bare(n)
                return "horario", "%s:%02d" % (v[:2], minutos), ap
            chave, valor = _minutos_para_duracao(n, minutos)
            return chave, valor, False
        if meia:
            # "Xh e meia" é sempre duração (não faz sentido como horário).
            if 1 <= n <= 3:
                return "duracao", _fmt_duracao_horas(n + 0.5), False
            if 3 < n <= 12:
                return "duracao_acima", "%s horas" % (
                    str(float(n) + 0.5).replace(".0", "")), False
            return "ambiguo", None, False
        # Bare "Nh": (a) marcadores explícitos; (b) pergunta; (d) regras.
        # V2.2.3: 4–11h sem período vira noite (default p/ show), APROXIMADO.
        if tem_marcador_horario and pergunta != "duracao":
            v, ap = _hora_bare(n)
            return "horario", v, ap
        if tem_marcador_duracao and pergunta != "horario":
            if 1 <= n <= 3:
                return "duracao", _fmt_duracao_horas(n), False
            if 3 < n <= 12:
                return "duracao_acima", "%d horas" % n, False
            return "ambiguo", None, False
        if pergunta == "horario":
            if 0 <= n <= 23:
                v, ap = _hora_bare(n)
                return "horario", v, ap
            return "ambiguo", None, False
        if pergunta == "duracao":
            if 1 <= n <= 3:
                return "duracao", _fmt_duracao_horas(n), False
            if 3 < n <= 12:
                return "duracao_acima", "%d horas" % n, False
            if 13 <= n <= 23:
                # Duração de 13h+ não existe: o cliente quis dizer o horário.
                return "horario", "%02d:00" % n, False
            return "ambiguo", None, False
        # Sem pergunta: 13–23h só pode ser horário; 1–12h é ambíguo.
        if 13 <= n <= 23:
            return "horario", "%02d:00" % n, False
        if 1 <= n <= 12:
            return "ambiguo", None, False
        return "ambiguo", None, False

    tokens = []
    for m in re.finditer(r"\b(\d{1,2})\s*h\s*(\d{2})\b", t):
        if _token_livre(m):
            tokens.append(("minutos", int(m.group(1)), int(m.group(2)), m))
            consumidos.append((m.start(), m.end()))
    for m in re.finditer(r"\b(\d{1,2})\s*h\b(?:\s*e\s*(?:meia|30))?", t):
        if _token_livre(m):
            meia = ("meia" in m.group(0)
                    or m.group(0).rstrip().endswith("30"))
            tokens.append(("hora", int(m.group(1)), meia, m))
            consumidos.append((m.start(), m.end()))
    tokens.sort(key=lambda tok: tok[3].start())
    for tipo, n, extra, m in tokens:
        if "horario" in out and "duracao" not in out \
                and "duracao_acima" not in out:
            # Complementar: horário já conhecido → o token é a duração.
            if tipo == "minutos":
                chave, valor = _minutos_para_duracao(n, extra)
                aprox = False
            elif extra:
                chave, valor, aprox = _resolver_token(n, meia=True)
            elif 1 <= n <= 3:
                chave, valor, aprox = "duracao", _fmt_duracao_horas(n), False
            elif 3 < n <= 12:
                chave, valor, aprox = "duracao_acima", "%d horas" % n, False
            else:
                continue
        elif ("duracao" in out or "duracao_acima" in out) \
                and "horario" not in out:
            # Complementar: duração já conhecida → o token é o horário.
            if tipo == "minutos":
                v, ap = _hora_bare(n)
                chave, valor, aprox = "horario", "%s:%02d" % (v[:2], extra), ap
            elif extra:
                continue  # "Xh e meia" não é horário
            else:
                v, ap = _hora_bare(n)
                chave, valor, aprox = "horario", v, ap
        elif tipo == "minutos":
            chave, valor, aprox = _resolver_token(n, minutos=extra)
        elif extra:
            chave, valor, aprox = _resolver_token(n, meia=True)
        else:
            chave, valor, aprox = _resolver_token(n)
        if chave == "ambiguo":
            out["tempo_ambiguo"] = {"valor": n, "unidade": "h"}
            break
        if chave == "horario":
            out["horario"] = valor
            if aprox:
                out["horario_aproximado"] = True
        elif chave in ("duracao", "duracao_acima"):
            out[chave] = valor
    return out


# RENATA V2.2.5 — tipos de espaço (item 12, manifestações do Bug 7):
# palavras genéricas de tipo de espaço — "salão de festas", "sítio",
# "buffet" — que descrevem ONDE o evento acontece, sem nomear um
# estabelecimento. Como resposta à pergunta de ambiente, registram
# `ambiente_tipo` (nunca viram `local` nem disparam busca no Maps).
# Ordem: expressões mais longas primeiro ("casa de festas" antes de
# "casa"). O rótulo é o que aparece no resumo/ficha.
_TIPOS_ESPACO = [
    ("salão de festas", "Salão de festas"),
    ("salao de festas", "Salão de festas"),
    ("casa de festas", "Casa de festas"),
    ("salão", "Salão de festas"),
    ("salao", "Salão de festas"),
    ("buffet", "Buffet"),
    ("sítio", "Sítio"),
    ("sitio", "Sítio"),
    ("chácara", "Chácara"),
    ("chacara", "Chácara"),
    ("espaço", "Espaço de eventos"),
    ("espaco", "Espaço de eventos"),
    ("ginásio", "Ginásio"),
    ("ginasio", "Ginásio"),
    ("quadra", "Quadra"),
    ("galpão", "Galpão"),
    ("galpao", "Galpão"),
    ("hotel", "Hotel"),
    ("condomínio", "Condomínio"),
    ("condominio", "Condomínio"),
    ("resort", "Resort"),
    ("restaurante", "Restaurante"),
    ("clube", "Clube"),
]


def _tipo_espaco_de_texto(t):
    """Devolve o rótulo do tipo de espaço presente no texto normalizado
    (ou None). Só casa o tipo genérico — "salão de festas", "sítio" —,
    nunca um nome próprio ("Di Branco")."""
    for expressao, rotulo in _TIPOS_ESPACO:
        if re.search(r"\b%s\b" % re.escape(expressao), t or ""):
            return rotulo
    return None


def _local_generico(tipo_texto):
    """True quando o local extraído é SÓ um tipo genérico de espaço
    ("Salao De Festas", "Buffet") — sem nome próprio. Usado na
    supressão de contexto (item 05/12): um tipo genérico respondendo à
    pergunta de ambiente NÃO é um novo local."""
    if not tipo_texto:
        return True
    import unicodedata as _ud
    def _sem_acento(w):
        return "".join(c for c in _ud.normalize("NFKD", w)
                       if not _ud.combining(c))
    palavras = [_sem_acento(w) for w in _normalizar(tipo_texto).split()
                if w not in ("de", "do", "da", "dos", "das", "em", "no",
                             "na", "o", "a", "os", "as")]
    if not palavras:
        return True
    # Palavras genéricas = as palavras das expressões de _TIPOS_ESPACO
    # ("salão de festas" → salão, festas; "casa de festas" → casa,
    # festas). Um local só com essas palavras é tipo, não nome próprio.
    # V2.2.5 (regressão V2.1-01): "sítio"/"chácara" NOMEIAM uma
    # propriedade específica ("lá no sítio" = o sítio do cliente) — não
    # são categoria de espaço e NÃO tornam o local genérico.
    genericas = {_sem_acento(w) for e, _r in _TIPOS_ESPACO
                 for w in e.split()
                 if w not in ("de", "do", "da", "dos", "das")
                 and w not in _TIPOS_ESPACO_LUGAR}
    genericas |= {"festa", "predio", "condominio", "residencial"}
    return all(w in genericas for w in palavras)


# V2.2.5 — palavras de _TIPOS_ESPACO que nomeiam um lugar específico
# (propriedade), não uma categoria de espaço: "lá no sítio" é o local.
_TIPOS_ESPACO_LUGAR = {"sítio", "sitio", "chácara", "chacara"}


def _mesmo_local(a, b):
    """True quando os dois nomes são o mesmo lugar — igualdade ou
    abreviação ("Balrom" é o mesmo que "Balrom Recepcoes"; "na balrom"
    NÃO é correção de local). Usado pelo handler de confirmação
    (resp=None) para não re-buscar o mesmo lugar."""
    a = (a or "").strip().lower()
    b = (b or "").strip().lower()
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


_RISADA_RE = re.compile(
    r"\b(k+|rs+|haha+|hehe+|hihi+|ue|ué|eita|oxe|vixe|aff|uai)\b")


def _limpar_risada(txt):
    """Remove risadas/interjeições de um candidato a local ("balrom
    kkk" → "balrom"; "ue kkkk" → ""). Nunca remove palavra de nome
    ("que" não casa — o \b protege o "ue" dentro de "que")."""
    if not txt:
        return txt
    limpo = _RISADA_RE.sub(" ", txt)
    return re.sub(r"\s+", " ", limpo).strip()


def _data_eh_referencia_passada(t, pos_data=None):
    """True quando a data explícita está numa narrativa de passado
    ("meu casamento foi dia 20/12"), sem marcador de correção/futuro
    ligado a ela. Data passada não é nova contratação."""
    trecho = t if pos_data is None else t[max(0, pos_data - 90):pos_data + 30]
    if re.search(r"\b(mudou|mudei|troquei|corrigindo|na verdade|"
                 r"passou para|remarcou|remarcar|nova data|"
                 r"quero outro|quero outra|agora (é|e|vai ser))\b", trecho):
        return False
    return bool(re.search(
        r"\b(foi|era|aconteceu|teve|fizeram|tocaram|conheci|conhecia|"
        r"assisti|vi voc|vi vcs|semana passada|ano passado|ontem|"
        r"anteontem|passad[oa])\b", trecho))


def _pergunta_som_texto(t):
    """Pergunta do cliente sobre som — dúvida, não afirmação sobre o
    local. Inclui "tem que levar som?" (bateria shadow)."""
    if not re.search(r"\bsom\b|estrutura", t or ""):
        return False
    return bool(re.search(
        r"(vocês|voces|vcs|a banda)\s+(levam|trazem|fornecem|tem|têm)\b[^.!]{0,30}\bsom\b[^.!]*\?|"
        r"\b(tem|precisa|precisamos|preciso|vai precisar|é preciso|"
        r"e preciso)\b[^?.!]{0,30}\b(levar|trazer)\b[^?.!]{0,20}\bsom\b|"
        r"\bquem\s+(leva|traz|fornece)\b[^?.!]{0,20}\bsom\b|"
        r"\bsom\b[^?.!]{0,25}\b(incluso|incluído|incluido)\b|"
        r"\b(incluso|incluído|incluido)\b[^?.!]{0,25}\bsom\b|"
        r"\bpreciso de (estrutura de )?som\b|"
        r"\b(vocês|voces|vcs)\s+(levam|trazem|fornecem)\s*\?|"
        r"\b(tem|já tem|ja tem|temos)\s+(estrutura de )?som\s*\?", t))


def _afirmacao_som_texto(t):
    """Afirmação explícita sobre som no local (separada da pergunta)."""
    # "tem som, ambiente fechado" (lista de infos) é afirmação;
    # "tem som?" / "tem som incluso?" é pergunta e não entra aqui.
    for _trecho in re.split(r"[,;]", t or ""):
        if "?" not in _trecho and re.search(
                r"\btem (estrutura de )?som\b", _trecho) \
                and not re.search(r"\btem que (levar|trazer)\b",
                                  _trecho):
            return True
    return bool(re.search(
        r"não tem (estrutura de )?som|nao tem (estrutura de )?som|"
        r"\bsem som\b|não temos som|nao temos som|"
        r"(o local|lá|la|o espaço|o espaco|a casa|o salão|o salao)\s+"
        r"(já\s+|ja\s+)?tem (estrutura de )?som|"
        r"\b(já tem|ja tem|temos|a gente tem)\s+(estrutura de )?som\b|"
        r"\btem (estrutura de )?som (no local|lá|la|aqui)\b", t or ""))


def _preferencia_fora_padrao(t):
    """Pedido abaixo do trio comercial mínimo. Devolve o rótulo da
    preferência solicitada ou None. "Voz e violão" NÃO é compacta."""
    if re.search(r"\b(só|so|apenas|somente)\s+(voz e violão|voz e violao|"
                 r"violão|violao|voz)\b|"
                 r"\b(voz e violão|voz e violao)\s+(só|so|apenas|somente)\b|"
                 r"\bquero\s+(só\s+)?(voz e violão|voz e violao)\b|"
                 r"\bformação\s+(só\s+)?(voz e violão|voz e violao)\b", t or ""):
        return "voz e violão"
    m = re.search(r"\b([12])\s*(integrantes?|músicos?|musicos?)\b", t or "")
    if m:
        return "%s integrante%s" % (m.group(1),
                                    "s" if m.group(1) == "2" else "")
    if re.search(r"\b(só|so|apenas)\s+(você|voce|o cantor|o di)\b", t or ""):
        return "só o cantor"
    return None


def _preferencia_economica_texto(t):
    return bool(re.search(
        r"\bmais\s+(barat[oa]|em conta|econômic[oa]|economic[oa])\b|"
        r"\bmenor\s+(preço|preco|valor|custo)\b|"
        r"\bopção\s+mais\s+em conta\b|\bopcao\s+mais\s+em conta\b|"
        r"\bformação\s+que\s+ficar\s+mais\s+em conta\b|"
        r"\bformacao\s+q\s+ficar\s+mais\s+em conta\b", t or ""))


def _intencao_contratacao_alta_texto(t):
    """Intenção elevada de fechar (contrato/assinatura), sem virar
    contratação confirmada. "Quero fechar um evento" sozinho é
    intenção de show, não acelera handoff."""
    return bool(re.search(
        r"\b(manda|mande|envia|envie|passa|passe)\b[^.!?]{0,25}\bcontrato\b|"
        r"\bquero\s+(fechar|contratar|assinar)\b[^.!?]{0,35}\b(contrato|agora|já|ja)\b|"
        r"\b(fechar|assinar)\s+(o\s+)?contrato\b|"
        r"\bpode\s+(mandar|enviar|passar)\s+(o\s+)?contrato\b|"
        r"^\s*quero fechar\s*[.!?]*$", t or ""))


def _desistencia_texto(t):
    """V2.3.1 — desistência inequívoca (intenção geral, não lista de
    frases): radical do verbo desistir em qualquer conjugação
    ("desisto" não casava com o antigo "desisti" — foi o bug do teste
    ao vivo: o cliente desistiu e a Renata continuou perguntando),
    negação de contratação/interesse e pedido de parar. Frustração
    sem desistência NÃO entra aqui (ver _frustracao_texto)."""
    return bool(re.search(
        r"\bdesist\w*\b|"
        r"\bn[ãa]o quero mais\b|\bn[ãa]o vou (mais )?contratar\b|"
        r"\bn[ãa]o tenho (mais )?interesse\b|"
        r"\bdeixa pra l[áa]\b|\besquece( isso)?\b|"
        r"\bcancela(r)?\s+(tudo|o evento|a contrata[çc][ãa]o|isso)\b|"
        r"\bpara por aqui\b|\bpode parar\b|\bn[ãa]o precisa mais\b",
        t or ""))


def _frustracao_texto(t):
    """V2.3.1 — frustração/reclamação SEM desistência: o cliente está
    irritado com o atendimento, mas não disse que desistiu. A Renata
    oferece o humano uma vez; não encerra nem insiste."""
    return bool(re.search(
        r"\bnao (ta |esta )?entend\w*\b|\bque demora\b|"
        r"\b(muita|quanta)(s)? pergunta(s)?\b|\bcans\w+ de responder\b|"
        r"\bvoce e (um )?robo\b|\bque (ia|robo) burra?\b|"
        r"\bpara de perguntar\b|\bchega de pergunta\b",
        t or ""))


_RE_REFERENCIA_GEO = re.compile(
    r"\b(ao lado d[aeo]s?|do lado d[aeo]s?|em frente (?:à|a|ao)|"
    r"na frente d[aeo]s?|frente (?:à|a|ao)|próxim[oa] (?:à|a|ao|d[aeo]s?)|"
    r"proxim[oa] (?:à|a|ao|d[aeo]s?)|perto d[aeo]s?|atrás d[aeo]s?|"
    r"atras d[aeo]s?|depois d[aeo]s?|antes d[aeo]s?|"
    r"na esquina d[aeo]s?|esquina d[aeo]s?|vizinh[oa] (?:à|a|ao|d[aeo]s?)|"
    r"colad[oa] (?:n[aeo]s?|ao|à)|defronte (?:à|a|ao))\s+"
    r"([a-zà-ú0-9][a-zà-ú0-9 ]*?)"
    r"(?=,|\.|;|\s+das?\s+\d|\s+às\s+\d|\s+as\s+\d|$)")


def _extrair_referencia_geo(t):
    """V2.3.4 (marketing 12/12, caso Maycon): ponto de referência
    geográfico ("ao lado do condomínio parque verde", "em frente à
    igreja") NÃO é o estabelecimento nem o tipo de espaço. Devolve
    (referencia_texto, t_sem_referencia) — o trecho sai do texto de
    extração de local/tipo/ocasião e fica registrado à parte."""
    m = _RE_REFERENCIA_GEO.search(t or "")
    if not m:
        return None, t
    nome = re.sub(r"\s+", " ", m.group(2)).strip()
    # corta rabo que não é nome (verbos/preposições soltas no fim)
    nome = re.sub(r"\s+(em|no|na|de|do|da|e|que|pra|para)$", "", nome)
    if not nome:
        return None, t
    referencia = ("%s %s" % (m.group(1), nome)).strip()
    sem = (t[:m.start()] + " " + t[m.end():])
    sem = re.sub(r"\s+", " ", sem).replace(" ,", ",").strip(" ,")
    return referencia, sem


def extrair(texto, referencia=None, pergunta=None, pergunta_parceiro=None):
    """Extrai os campos que o cliente informou. Não inventa nada: só registra
    o que foi detectado no texto. V2.3.1 — `pergunta_parceiro` é o 2º
    campo da pergunta combinada (ex.: estilos+integrantes): a resposta
    ao parceiro também é resposta em contexto."""
    t = _normalizar(texto)
    # V2.3 — typo de período sem espaço ("de 2h d atarde" = 14h, teste
    # real 11/12/2026): normaliza antes de qualquer extração para o
    # fallback determinístico também acertar o período.
    t = re.sub(r"\bd\s+atarde\b", "da tarde", t)
    t = re.sub(r"\bd\s+anoite\b", "da noite", t)
    ref = referencia or datetime.now()
    out = {}

    # --- data: DD/MM/AAAA, DD/MM, "12 de dezembro", dia da semana ---
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
    if m:
        out["data"] = "%02d/%02d/%04d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    else:
        m = re.search(r"(\d{1,2})/(\d{1,2})\b", t)
        if m:
            ano = ref.year
            try:
                d = datetime(ano, int(m.group(2)), int(m.group(1)))
                if d < ref:
                    d = datetime(ano + 1, int(m.group(2)),
                                 int(m.group(1)))
                out["data"] = d.strftime("%d/%m/%Y")
            except ValueError:
                # Data inexistente informada (30/02): registra como
                # informada, sem quebrar o fluxo (V2-55).
                out["data"] = "%02d/%02d/%04d" % (
                    int(m.group(1)), int(m.group(2)), ano)
        else:
            m = re.search(r"(\d{1,2})\s+de\s+([a-zç]+)(?:\s+de\s+(\d{4}))?", t)
            if m and m.group(2) in MESES:
                ano = int(m.group(3)) if m.group(3) else ref.year
                out["data"] = "%02d/%02d/%04d" % (int(m.group(1)), MESES[m.group(2)], ano)
            else:
                # V2.3 — referência ao PASSADO não é data do evento
                # (teste real 11/12/2026: "conheci vcs sabado no evento
                # que vcs fizeram" virou 19/12/2026 + alarme de agenda;
                # o Luna não extraiu data). Dia da semana só vira data
                # sem marcador de passado na mensagem — o fallback não
                # inventa; quem interpreta a narrativa é o Luna.
                _passado = re.search(
                    r"\b(conheci|conhecia|vi voc|vi vcs|assisti|"
                    r"fizeram|tocaram|foi|era|passad[oa]|semana passada|"
                    r"ontem|anteontem)\b", t)
                # V2.3 (bateria shadow 11/12/2026 23:10): "sábado que
                # vem"/"próximo sábado" é referência vaga (esta semana
                # ou a outra?) — o Luna marcou a_definir e estava
                # certo; o fallback NÃO inventa data, pergunta.
                _vago = re.search(r"\b(que vem|próximo|proximo|"
                                  r"semana que vem)\b", t)
                if not _passado and _vago and any(
                        nome in t for nome in DIAS_SEMANA):
                    out["a_definir"] = ["data"]
                elif not _passado:
                    for nome, dow in DIAS_SEMANA.items():
                        if nome in t:
                            delta = (dow - ref.weekday()) % 7
                            if delta == 0:
                                delta = 7
                            d = ref + timedelta(days=delta)
                            out["data"] = d.strftime("%d/%m/%Y")
                            break
    # Ajuste fino V2.3 — data explícita condicionada ao contexto:
    # "meu casamento foi dia 20/12" é referência ao passado, não nova
    # contratação. Se houver outra data futura/correção na mesma
    # mensagem, ela é a candidata; sem isso, nenhuma data é extraída.
    if out.get("data"):
        _padroes_data = list(re.finditer(
            r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b|"
            r"\b(\d{1,2})\s+de\s+([a-zç]+)(?:\s+de\s+(\d{4}))?\b", t))
        _escolhida = None
        for _m in _padroes_data:
            if _data_eh_referencia_passada(t, _m.start()):
                continue
            if _m.group(1):
                _dia, _mes = int(_m.group(1)), int(_m.group(2))
                _ano = int(_m.group(3)) if _m.group(3) else ref.year
            elif _m.group(5) in MESES:
                _dia, _mes = int(_m.group(4)), MESES[_m.group(5)]
                _ano = int(_m.group(6)) if _m.group(6) else ref.year
            else:
                continue
            try:
                _d = datetime(_ano, _mes, _dia)
            except ValueError:
                # Data inexistente explícita: preserva como informada
                # (não é referência ao passado nem quebra o fluxo).
                _escolhida = "%02d/%02d/%04d" % (_dia, _mes, _ano)
                break
            if not (_m.group(3) or _m.group(6)) and _d.date() < ref.date():
                _d = datetime(_ano + 1, _mes, _dia)
            _escolhida = _d.strftime("%d/%m/%Y")
            break
        if _padroes_data and _escolhida is None:
            del out["data"]
            out["referencia_passado"] = True
        elif _escolhida:
            out["data"] = _escolhida
    # V2.2.4 — data PARCIAL: só o dia ("dia 14", ou "14" como resposta à
    # pergunta da data). Nunca vira data definitiva sem o mês — o fluxo
    # pergunta só o que falta ("Dia 14 agora de dezembro mesmo?").
    if "data" not in out and not out.get("data_indefinida") \
            and not out.get("referencia_passado"):
        m = re.search(r"\bdia\s+(\d{1,2})\b", t)
        if m:
            out["data_parcial"] = {"dia": int(m.group(1))}
        elif pergunta == "data":
            m = re.search(r"^\s*(\d{1,2})\s*[.!?]*\s*$", t)
            if m:
                out["data_parcial"] = {"dia": int(m.group(1))}
        # Mês pelado ("dezembro") com dia já conhecido: o fluxo combina
        # dia + mês na data definitiva.
        m_mes = re.search(
            r"\b(janeiro|fevereiro|março|marco|abril|maio|junho|julho|"
            r"agosto|setembro|outubro|novembro|dezembro)\b", t)
        if m_mes and "data_parcial" in out:
            out["data_parcial"]["mes"] = MESES[m_mes.group(1)]
        elif m_mes and pergunta == "data":
            out["data_parcial"] = {"mes": MESES[m_mes.group(1)]}

    # V2.2.4 — período do dia ("no período da tarde", "de manhã", "à
    # noite"): registrado SÓ a partir da menção explícita; quando um
    # horário concreto chega, o período é descartado (o resumo NUNCA
    # mostra "período da tarde" e "20h" ao mesmo tempo).
    m_per = re.search(
        r"\b(período|periodo)\s+da\s+(manhã|manha|tarde|noite)\b", t)
    if m_per:
        out["periodo"] = {"manhã": "manhã", "manha": "manhã",
                          "tarde": "tarde", "noite": "noite"}[m_per.group(2)]
    elif re.search(r"\bde manhã\b|\bpela manhã\b", t):
        out["periodo"] = "manhã"
    elif re.search(r"\bà tarde\b|\bde tarde\b|\bpela tarde\b", t):
        out["periodo"] = "tarde"
    elif re.search(r"\bà noite\b|\bde noite\b|\bpela noite\b", t):
        out["periodo"] = "noite"

    # V2.2.4 — "eu ja falei": o cliente diz que já informou algo (o fluxo
    # só usa quando o campo pendente é a data com dia já conhecido).
    if re.search(r"\b(eu )?j[áa] falei\b|\bj[áa] (te )?falei\b|"
                 r"\bj[áa] disse\b", t):
        out["ja_falei"] = True

    # V2.2.3 — "ainda não sei" só é indefinição de DATA quando a pergunta é
    # a data (ou não há pergunta); com outra pergunta, o campo indefinido é
    # o da pergunta (tratado no bloco "não sei" abaixo).
    if "não sei a data" in t or "sem data" in t or (
            "ainda não sei" in t and (pergunta in (None, "data")
                                      or "data" in t)):
        out["data_indefinida"] = True

    # --- horário e duração (interpretação CONTEXTUAL, RENATA V2.2.2) ---
    # A extração vive em _extrair_tempo(): (a) intenção explícita na
    # mensagem; (b) contexto da última pergunta (`pergunta`); (c) info
    # anterior (tempo_ambiguo, resolvido pelo chamador); (d) regras
    # gerais; (e) esclarecimento (tempo_ambiguo).
    out.update(_extrair_tempo(t, pergunta=pergunta))

    # V2.3.4: ponto de referência separado do estabelecimento — o
    # trecho sai da extração seguinte (local/tipo/ocasião/estilos).
    _ref_geo, t = _extrair_referencia_geo(t)
    if _ref_geo:
        out["ponto_referencia"] = _ref_geo

    # V2.3.4: intenção de disponibilidade (saudação adaptada) e
    # pedidos explícitos de material/Instagram (decisões A/B).
    if re.search(r"disponibilidade|data livre|agenda livre|"
                 r"tem vaga|est[aá] livre|t[aá] livre", t):
        out["intencao_disponibilidade"] = True
    _m_video = re.search(
        r"(?:tem|manda|envia|passa|mostra|algum|alguma|quero ver|"
        r"queria ver)[^.!?]{0,30}\b(v[ií]deo|registro|reels?)\b"
        r"[^.!?]{0,30}", t)
    if _m_video or re.search(r"\b(v[ií]deo|registro)\s+de\s+", t):
        _estilo_pedido = None
        for _e in ESTILOS_KEYWORDS:
            if _e in t:
                _estilo_pedido = ("forró" if _e == "forro" else
                                  "axé" if _e == "axe" else _e)
                break
        out["pedido_video_explicito"] = _estilo_pedido or True
    if re.search(r"mais v[ií]deos|outros v[ií]deos|onde (?:vejo|conhe[cç]o)|"
                 r"instagram|insta\b", t):
        out["pedido_mais_videos"] = True

    # V2.2.3 — evento em casa: residência, não estabelecimento. O flag é
    # usado pelo fluxo (esclarecer residência × estabelecimento) e impede
    # que "em casa" vire local/cidade.
    if re.search(r"\bem casa\b|\bna minha casa\b|\bno meu apartamento\b|"
                 r"\bna casa d[aeo]\b", t):
        out["em_casa"] = True

    # --- tipo de evento ---
    # RENATA V2 — natureza ambígua: dois tipos possíveis ("aniversário ou
    # casamento?") não definem o tipo; registra tipo_ambiguo e deixa o
    # fluxo perguntar explicitamente (MSG_TIPO). "Aniversário de 15 anos"
    # é quinze_anos, não ambiguidade com aniversário.
    tipos_encontrados = []
    for tipo, kws in TIPOS_KEYWORDS:
        # "bar" só como palavra inteira: "o mais barato" é preferência
        # econômica, nunca ocasião bar (bateria shadow).
        if any((re.search(r"\bbar\b", t) if k == "bar" else k in t)
               for k in kws):
            tipos_encontrados.append(tipo)
    if "quinze_anos" in tipos_encontrados and "aniversario" in tipos_encontrados:
        tipos_encontrados.remove("aniversario")
    if len(tipos_encontrados) >= 2:
        out["tipo_ambiguo"] = True
        out["tipos_possiveis"] = tipos_encontrados
    elif tipos_encontrados:
        out["tipo_evento"] = tipos_encontrados[0]
    # V2.3.4 (caso Samuel): "vai ser 60 anos" é aniversário COM
    # particularidade preservada — nunca só "Aniversário" no resumo.
    _m_anos = re.search(
        r"\b(?:vai ser|é|e|fazer|faz|completa|completando|anivers[aá]rio de|"
        r"festa de)\s+(?:de\s+)?(\d{1,3})\s*anos\b", t)
    if _m_anos and int(_m_anos.group(1)) != 15:
        if not out.get("tipo_evento"):
            out["tipo_evento"] = "aniversario"
        if out.get("tipo_evento") == "aniversario":
            out["ocasiao_informada"] = ("Aniversário de %s anos"
                                        % _m_anos.group(1))

    # --- som no local ---
    # V2.3 + ajuste fino: PERGUNTA do cliente sobre som ("vocês levam
    # som?", "tem que levar som?") é dúvida para o Alex — nunca
    # afirmação sobre a estrutura do local. Só uma afirmação explícita
    # separada ("não tem som; vocês levam?") preenche som_no_local.
    if _pergunta_som_texto(t):
        out["pergunta_som"] = True
    if re.search(r"não tem (estrutura de )?som|nao tem (estrutura de )?som|"
                 r"\bsem som\b|não temos som|nao temos som", t):
        out["som_no_local"] = "nao"
    elif _afirmacao_som_texto(t):
        out["som_no_local"] = "sim"
    elif re.search(r"não sei (se tem|se o local tem)|não sei.*som", t) \
            and not out.get("pergunta_som"):
        out["som_no_local"] = "nao_sabe"
    # V2.2.3 — sim/não pelo CONTEXTO (resposta à pergunta de som): "ja sim",
    # "ta tem", "tem sim", "a gente tem" = tem som; "não não", "tem não" =
    # não tem. "ainda não" = não no momento (aguardando confirmação);
    # "acho que tem" = sim não confirmado; "vocês levam" = o cliente pede
    # que a banda leve a estrutura (o local não tem).
    if "som_no_local" not in out and pergunta == "som_no_local" \
            and not out.get("pergunta_som"):
        if re.search(r"\b(acho que tem|acho que tem sim)\b", t):
            out["som_no_local"] = "sim"
            out["campo_estados"] = {"som_no_local": "AGUARDANDO_CONFIRMACAO"}
        elif re.search(r"\b(vou ver com o salão|vou ver com o salao|"
                       r"vou confirmar|vou verificar|vou perguntar)\b", t):
            out["campo_estados"] = {"som_no_local": "AGUARDANDO_CONFIRMACAO"}
        elif re.search(r"\b(ainda não|ainda nao)\b", t):
            out["som_no_local"] = "nao"
            out["campo_estados"] = {"som_no_local": "AGUARDANDO_CONFIRMACAO"}
        elif re.search(r"\b(vocês levam|voces levam|vcs levam|vc leva|"
                       r"a gente precisa levar|precisa levar|precisam levar|"
                       r"a gente leva|tem que levar|precisa trazer|"
                       r"vocês trazem|voces trazem)\b", t):
            out["som_no_local"] = "nao"
            out["som_solicitado"] = True
        elif re.search(r"\b(não não|nao nao|tem não|tem nao)\b", t):
            out["som_no_local"] = "nao"
        # V2.2.4 — "Não tem" pelado como resposta à pergunta de som (teste
        # 2 ao vivo, 11/12/2026: o som se perdeu e o resumo ficou sem a
        # linha de som). Só vale como mensagem inteira, no contexto da
        # pergunta de som — fora dele, "não tem" é ambíguo.
        elif re.search(r"^\s*(não|nao)?\s*,?\s*(não tem|nao tem)\s*[.!?]*\s*$", t):
            out["som_no_local"] = "nao"
        elif re.search(r"\b(já sim|ja sim|tá, tem|ta, tem|tá tem|ta tem|"
                       r"tem sim|a gente tem|tem lá|tem la|já temos|"
                       r"ja temos|temos sim|isso mesmo|exatamente)\b", t):
            out["som_no_local"] = "sim"
        elif re.search(r"^\s*(sim|tem)\s*$", t):
            out["som_no_local"] = "sim"
        elif re.search(r"^\s*(não|nao)\s*$", t):
            out["som_no_local"] = "nao"

    # --- ambiente ---
    if "parcialmente aberto" in t or "parcial" in t:
        out["ambiente"] = "parcial"
    elif "aberto" in t:
        out["ambiente"] = "aberto"
    elif "fechado" in t:
        out["ambiente"] = "fechado"
    # V2.2.5 — tipo de espaço (item 12): "salão de festas" / "sítio" /
    # "buffet" descrevem o espaço, sem nomear o estabelecimento —
    # registram ambiente_tipo, nunca local. Vale em qualquer contexto
    # (resposta à pergunta de ambiente, resposta tardia, mensagem
    # combinada) — o tipo de espaço é um dado, não uma pergunta.
    tipo_espaco = _tipo_espaco_de_texto(t)
    if tipo_espaco:
        out["ambiente_tipo"] = tipo_espaco

    # --- público ---
    m = re.search(r"(\d+)\s*(pessoas|convidados|gente)", t)
    if m:
        out["publico"] = int(m.group(1))
        if re.search(r"\bumas?\s+%d\b" % out["publico"], t):
            out["publico_aproximado"] = True
        # "até 35 pessoas" / "no máximo 35 pessoas" = teto, não confirmado.
        if re.search(r"\b(m[aá]ximo|at[eé])\b", t[:m.start()]):
            out["publico_maximo"] = True
    # V2.3.2 — anti-invenção (parecer do marketing 12/12/2026): número
    # só vira público com evidência semântica de pessoas/convidados na
    # mensagem, ou como resposta à pergunta de público. "terminar umas
    # 10" é término, nunca "cerca de 10 pessoas" (caso real 12/12: a
    # camada era este fallback — "umas N" pelado virava público).
    _evidencia_publico = bool(re.search(
        r"\b(pessoas|convidados|gente|público|publico|galera)\b", t)) \
        or pergunta == "publico" or pergunta_parceiro == "publico"
    # V2.2.3 — "no máximo 35" / "máximo de 35" / "até 35" = teto,
    # não público confirmado (distinguir máximo de confirmado).
    if "publico" not in out:
        m = re.search(
            r"\b(?:no\s+)?m[aá]ximo(?:\s+de)?\s+(\d{1,3})\b(?!\s*horas?\b)", t)
        if not m:
            m = re.search(
                r"\bat[eé]\s+(\d{1,3})\b(?!\s*horas?\b)", t)
        # Ressalva do marketing 12/12/2026 (fallback conservador): o
        # fallback NÃO grava com permissão maior que o Luna — teto sem
        # evidência de pessoas/pergunta de público não vira público em
        # nenhuma hipótese ("no máximo 35" respondendo repertório não
        # é público; a exceção antiga ">23 não pode ser horário" caiu).
        if m and not _evidencia_publico:
            m = None
        if m:
            out["publico"] = int(m.group(1))
            out["publico_maximo"] = True
    # "umas 100 pessoas" já caiu no bloco com evidência acima; "umas N"
    # pelado NÃO é público sem evidência (pode ser horário/término).
    if "publico" not in out and _evidencia_publico:
        m = re.search(
            r"\bumas?\s+(\d{2,3})\b"
            r"(?!\s*(?:horas?\b|h\b|e\s+meia\b|da noite|de noite|à noite|da tarde|"
            r"da manhã|da manha))", t)
        if m:
            out["publico"] = int(m.group(1))
            out["publico_aproximado"] = True
    # V2.2.3 — número pelado como resposta à pergunta de público: "35".
    if "publico" not in out and pergunta == "publico":
        m = re.search(r"^\s*(umas?\s+)?(\d{1,3})\s*$", t)
        if m:
            out["publico"] = int(m.group(2))
            if m.group(1):
                out["publico_aproximado"] = True
    # V2.2.3 — público não quantificado ("só uma galera", "pouquinha gente"):
    # não é número — registra como indefinido, não inventa valor.
    if "publico" not in out and pergunta == "publico":
        if re.search(r"\b(só uma galera|uma galera|pouquinha gente|"
                     r"pouca gente|só um pessoal|um pessoal)\b", t):
            out["publico_indefinido"] = True

    # --- estilos ---
    estilos = []
    for e in ESTILOS_KEYWORDS:
        if e in t:
            estilos.append("forró" if e == "forro" else ("axé" if e == "axe" else e))
    if estilos:
        out["estilos"] = estilos

    # --- formação: nº de integrantes / instrumentos ---
    # V2.3.1 — contexto da formação vale também quando ela é o
    # parceiro da pergunta combinada (estilos+integrantes): responder
    # "enxuta" à opção que a própria Renata ofereceu ("formação
    # enxuta ou banda toda?") é resposta em contexto, não gíria nova.
    _ctx_formacao = pergunta == "integrantes" \
        or pergunta_parceiro == "integrantes"
    # Ajuste fino V2.3 — preferência ≠ formação confirmada: pedido
    # abaixo do trio (voz e violão) e preferência econômica são
    # registrados para alinhamento do Alex, sem virar "compacta".
    _fora_padrao = _preferencia_fora_padrao(t)
    if _fora_padrao:
        out["formacao_preferencia_solicitada"] = _fora_padrao
        out["formacao_fora_do_padrao"] = True
        out["formacao_requer_alinhamento_alex"] = True
    if _preferencia_economica_texto(t):
        out["preferencia_economica"] = True
        out.setdefault("formacao_preferencia_solicitada",
                       "opção mais econômica possível")
        out["formacao_requer_alinhamento_alex"] = True
    m = re.search(r"(\d+)\s*integrantes?", t)
    if m:
        out["integrantes"] = int(m.group(1))
    elif "trio" in t or "3 músicos" in t or "tres musicos" in t:
        out["integrantes"] = 3
    elif "quarteto" in t or "4 músicos" in t or "quatro integrantes" in t:
        out["integrantes"] = 4
    # V2.2.4 — "Completa" NÃO presume nº de integrantes nem instrumentos
    # (marketing, 11/12/2026): registra como PREFERÊNCIA, salvo se uma
    # opção específica tiver sido oferecida antes. "banda completa" →
    # preferencia, nunca integrantes=7 (o bug dos 3 testes ao vivo:
    # "Completa" respondida e nada no resumo).
    elif "banda completa" in t or "formação completa" in t \
            or "formacao completa" in t \
            or re.search(r"^\s*(é|e)?\s*completa\s*[.!?]*$", t) \
            or (_ctx_formacao and "completa" in t):
        out["formacao_preferencia"] = "completa"
    elif "formação compacta" in t or "formacao compacta" in t:
        out["integrantes"] = 3
        out["formacao_preferencia"] = "compacta"
    # V2.2.3 — "mais compacta" / "não quero tanta gente" são afirmações de
    # formação inconfundíveis: valem em qualquer contexto (o cliente pode
    # informar espontaneamente, fora da pergunta de formação). "pouca gente"
    # / "pouquinha gente" ficam restritas à pergunta de formação, porque
    # também podem ser público não quantificado.
    # V2.2.4 — "o mínimo possível" = menor formação; "banda reduzida" /
    # "banda reeuzida" (erro de digitação do teste 1) = reduzida.
    elif re.search(r"\b(mais\s+)?compactad[ao]\b|\b(mais\s+)?compacta\b|"
                   r"não quero tanta gente|nao quero tanta gente|"
                   r"o m[ií]nimo (de m[úu]sicos )?poss[ií]vel|"
                   r"menor formação poss[ií]vel|menor formacao possivel|"
                   r"banda (enxutinha|enxuta|reduzida|reeuzida|reduzda)", t):
        out["integrantes"] = 3
        out["formacao_preferencia"] = "compacta"
        out["integrantes_aproximado"] = True
    elif _ctx_formacao and re.search(
            r"pouca gente|pouquinha gente|reduzida", t):
        out["integrantes"] = 3
        out["formacao_preferencia"] = "compacta"
        out["integrantes_aproximado"] = True
    # V2.3.1 — opção oferecida pela própria Renata, respondida pelada
    # no contexto da formação ("enxuta", "banda toda"), e comparativo
    # aplicado à formação ("formação menor"): preferência validada
    # que precisa chegar ao resumo (integridade estado→resumo, P0).
    # Fora do contexto, "enxuta" solta não vira formação.
    elif _ctx_formacao and re.search(
            r"^\s*(a\s+)?(mais\s+)?enxut[ao]\s*[.!?]*$|"
            r"\bforma[çc][ãa]o\s+(mais\s+)?(enxut[ao]|menor|reduzida)\b|"
            r"\bmenos\s+integrantes\b|\bmenor\s+(número|numero)\s+de\s+integrantes\b|"
            r"\b(mais\s+)?enxut[ao]\s+mesmo\b", t):
        out["formacao_preferencia"] = "compacta"
    elif _ctx_formacao and re.search(
            r"^\s*(a\s+)?banda\s+toda\s*[.!?]*$|"
            r"\bforma[çc][ãa]o\s+(mais\s+)?(maior|completa)\b", t):
        out["formacao_preferencia"] = "completa"
    if out.get("formacao_fora_do_padrao"):
        # Fora do padrão nunca é apresentado como compacta confirmada.
        # Contagem explícita (1/2) fica registrada como solicitação;
        # "voz e violão" não presume número comercial de integrantes.
        out.pop("formacao_preferencia", None)
        if not re.search(r"\b[12]\s*(integrantes?|músicos?|musicos?)\b", t):
            out.pop("integrantes", None)
            out.pop("integrantes_aproximado", None)
    # V2.2.3 — negação junto ao instrumento ("não quero sanfona", "sem
    # sanfona", "sanfona não") NÃO extrai o instrumento como escolhido.
    instr = []
    for i in INSTRUMENTOS_KEYWORDS:
        if i in t and not re.search(
                r"\b(não|nao|sem|dispenso)\b[^.]{0,20}%s|%s[^.]{0,20}\b(não|nao)\b"
                % (re.escape(i), re.escape(i)), t):
            instr.append(i)
    if instr:
        out["instrumentos_adicionais"] = [
            "percussão" if i == "percussao" else i for i in instr]

    # --- endereço completo (rua/avenida + número), antes do local, para
    # "na rua X, 123" não virar nome de estabelecimento. O padrão de rua
    # (com número) tem prioridade sobre o "endereço é ..." genérico.
    m = re.search(
        r"\b(rua|r\.|avenida|av\.?|travessa|estrada|rodovia|alameda|"
        r"praça|praca|ladeira|beco)\s+"
        r"([a-zà-ú][a-zà-ú ,.'-]*?\d+(?:\s+[a-zà-ú]+)?)", t)
    if m:
        out["endereco"] = (
            m.group(1) + " " + m.group(2)).strip().title()
    else:
        m = re.search(
            r"\bendereço\s*(?:é|:)?\s*([a-zà-ú0-9][a-zà-ú0-9 ,.'-]*?)"
            r"(?:,|\.|$)", t)
        if m and m.group(1).strip():
            out["endereco"] = m.group(1).strip().title()

    # --- local: cidade / bairro / espaço (CASE-INSENSITIVE — correção da
    # causa raiz do loop "balrom" de 11/12/2026: "na balrom recepcoes" vinha
    # em minúsculas e o regex antigo exigia palavra CAPITALIZADA, então o
    # local nunca era extraído e a etapa 5 repetia a pergunta). Usa o texto
    # normalizado (minúsculas) e recompõe com title(). ---
    m = re.search(r"\bem\s+([a-zà-ú]+(?:\s+[a-zà-ú]+){0,2})", t)
    if m:
        cand = m.group(1).strip()
        # Bairro conhecido ("em boa viagem") tem prioridade sobre cidade.
        achado_bairro = None
        for n in (3, 2, 1):
            partes = cand.split()
            if len(partes) >= n:
                pedaco = " ".join(partes[:n])
                if pedaco in BAIRROS_CONHECIDOS:
                    achado_bairro = pedaco
                    break
        if achado_bairro:
            out["bairro"] = achado_bairro.title()
        else:
            palavras = []
            for w in cand.split():
                if w in ("no", "na", "bairro", "em", "da", "de", "do",
                         "das", "dos", "para", "saber", "e", "que"):
                    break
                palavras.append(w)
            # V2.2.3: gíria não faz parte do nome ("camaragibe msm").
            palavras = [w for w in palavras if w not in ("msm", "mesmo")]
            cidade = " ".join(palavras[:2])
            if cidade and cidade.split()[0] not in _EM_EXCLUSOES:
                out["cidade"] = cidade.title()
    # V2.2.4 — REGIÃO/REFERÊNCIA ("Muro alto, em Ipojuca", "Praia de Muro
    # Alto"): a região NÃO é o estabelecimento — é o lugar de referência
    # dentro do qual fica o espaço do show (hotel, condomínio, resort,
    # residência...). Registra local_regiao e NÃO local; a Renata depois
    # identifica o estabelecimento dentro da região.
    m_reg = re.search(
        r"^\s*(praia(?:\s+d[aeo])?\s+[a-zà-ú]+(?:\s+[a-zà-ú]+){0,2}|"
        r"muro alto|porto de galinhas|morro\s+[a-zà-ú]+|"
        r"lagoa\s+[a-zà-ú]+|parque\s+[a-zà-ú]+|serra\s+[a-zà-ú]+|"
        r"ilha\s+[a-zà-ú]+|mirante\s+[a-zà-ú]+)"
        r"\s*,?\s+em\s+([a-zà-ú]+(?:\s+[a-zà-ú]+){0,1})", t)
    if m_reg:
        out["local_regiao"] = m_reg.group(1).strip().title()
        if "cidade" not in out:
            out["cidade"] = m_reg.group(2).strip().title()
    # V2.2.4 — região pelada, sem cidade ("Praia de Muro Alto" sozinha):
    # a região é o lugar de referência; a cidade vem depois (ou do Maps).
    if "local_regiao" not in out:
        m_reg2 = re.search(
            r"^\s*(praia(?:\s+d[aeo])?\s+[a-zà-ú]+(?:\s+[a-zà-ú]+){0,2}|"
            r"muro alto|porto de galinhas|morro\s+[a-zà-ú]+|"
            r"lagoa\s+[a-zà-ú]+|parque\s+[a-zà-ú]+|serra\s+[a-zà-ú]+|"
            r"ilha\s+[a-zà-ú]+|mirante\s+[a-zà-ú]+)\s*[.!?]?$", t)
        if m_reg2:
            out["local_regiao"] = m_reg2.group(1).strip().title()
    # "bairro de Boa Viagem": a preposição (de/do/da/dos/das) NÃO faz parte
    # do nome do bairro — sem o salto, "de Boa" virava bairro "De Boa".
    m = re.search(r"\bbairro\s+(?:d[aeo]s?\s+)?([a-zà-ú]+(?:\s+[a-zà-ú]+)?)", t)
    if m:
        out["bairro"] = m.group(1).strip().title()
    m = re.search(
        r"\b(?:no|na)\s+((?:salão|salao|espaço|espaco|sítio|sitio|buffet|"
        r"clube|igreja|hotel|restaurante|chácara|chacara|condomínio|"
        r"condominio|casa de festas?|ballroom|balrom|recanto|rancho|"
        r"fazenda|quintal|terraço|terraco)\b"
        r"(?:\s+[a-zà-ú]+(?:\s+[a-zà-ú]+){0,2})?)"
        r"(?:,|\.|$|(?=\s+(?:às?|dia|em|no|na|com|para|que|e|a)\b))", t)
    if m:
        nome = _limpar_local(m.group(1))
        # V2.2.5 — risada no fim do nome ("no balrom kkk") não é local.
        nome = _limpar_risada(nome)
        if nome:
            out["local"] = nome.title()
    if "local" not in out:
        candidatos = []
        for cm in re.finditer(
                r"\b(?:no|na)\s+([a-zà-ú]+(?:\s+[a-zà-ú]+){0,2})", t):
            cand = _limpar_local(cm.group(1))
            # V2.2.5 — risada/interjeição no fim do nome ("no balrom
            # kkk") não faz parte do local: remove e usa o resto.
            cand = _limpar_risada(cand)
            # "no bairro X" / "na cidade X" não é nome de estabelecimento:
            # descarta o candidato inteiro (o bairro/cidade já tem regex
            # próprio acima).
            if not cand or cand.split()[0] in ("bairro", "cidade"):
                continue
            if cand.split()[0] not in _LOCAL_EXCLUSOES:
                candidatos.append(cand)
        if candidatos:
            out["local"] = candidatos[-1].title()
    # V2.2.3 — nome de estabelecimento SEM preposição: "la ba balrom"
    # (o cliente digitou "ba" em vez de "na"). O tipo de espaço (balrom,
    # salão, buffet...) identifica o local mesmo sem "no"/"na".
    if "local" not in out:
        m = re.search(
            r"\b((?:salão|salao|espaço|espaco|sítio|sitio|buffet|"
            r"clube|igreja|hotel|restaurante|chácara|chacara|condomínio|"
            r"condominio|casa de festas?|ballroom|balrom|recanto|rancho|"
            r"fazenda|quintal|terraço|terraco)\b"
            r"(?:\s+[a-zà-ú]+(?:\s+[a-zà-ú]+){0,1})?)"
            r"(?:,|\.|$|(?=\s+(?:às?|dia|em|no|na|com|para|que|e|a)\b))", t)
        if m:
            nome = _limpar_local(m.group(1))
            # V2.2.5 — risada no fim do nome ("balrom kkk") não é local.
            nome = _limpar_risada(nome)
            if nome:
                # Tipo genérico sem nome ("vou ver com o salão") não é
                # local; só "balrom"/"ballroom" valem sozinhos como nome.
                palavras = nome.split()
                if len(palavras) == 1 and palavras[0].lower() not in (
                        "balrom", "ballroom"):
                    nome = None
                else:
                    out["local"] = nome.title()
    # V2.2.3 — resposta curta à pergunta de local: o nome pelado ("balrom",
    # "Pub Pizza") É o local. Só vale no contexto da pergunta e sem outros
    # dados na mensagem (data, hora, número, pessoas). NÃO vale quando a
    # mensagem é um tipo de evento ("aniversário" não é um lugar), nem um
    # reconhecimento ("sim", "certo"), nem uma confirmação anafórica
    # ("pode ser esse aí" confirma a opção apresentada — não é um lugar).
    # V2.2.4 — "Isso" pelado (resposta à confirmação do local) JAMAIS é
    # um local: no teste 3 ao vivo (11/12/2026, Kamily) o "Isso" virou
    # local="Isso", zerou a busca e a pesquisa seguinte apresentou a
    # cidade (Ipojuca) como se fosse o espaço. Anáforas e confirmações
    # ("isso", "esse", "sim sim") estão na lista de exclusão.
    # V2.3.1 — mensagem com outra intenção (desistência, frustração)
    # não é nome de lugar: sem evidência de local, nada é gravado
    # (anti-contaminação).
    if "local" not in out and pergunta in ("local", "cidade_bairro",
                                           "local_tipo") \
            and not out.get("em_casa") and not out.get("tipo_evento") \
            and "local_regiao" not in out \
            and "cidade" not in out \
            and not _desistencia_texto(t) and not _frustracao_texto(t) \
            and not re.search(r"\bessa hora mesmo\b|\bisso mesmo\b|"
                              r"\bpode ser\b|\besse aí\b|\bexatamente\b|"
                              r"\bisso aí\b|\bisso\b|\besse\b|\bessa\b|"
                              r"\bisto\b|\beste\b|\besta\b|\baguardo\b|"
                              r"\baguardando\b|\besperando\b|"
                              r"\bvalores?\b|\bpreço\b|\bpreco\b|"
                              r"\bmanda\b|\bmandar\b", t):
        txt = t.strip()
        txt = re.sub(r"^(o local (é|e)|vai ser|é o|é a|aqui|lá|la|na|no|em)\s+", "", txt)
        # V2.2.5 — risada/interjeição em qualquer posição invalida o nome
        # pelado ("ue kkkk" → "" — nunca vira local; "balrom kkk" →
        # "balrom"). Camada (b) do item 05: proteção determinística.
        txt = _limpar_risada(txt)
        palavras = txt.split()
        # V2.3.1 — forma de nome, não de frase: nome de estabelecimento
        # não começa com palavra de função ("que...", "eu...", "vou...")
        # nem traz cláusula separada por vírgula. Proteção geral por
        # evidência/forma — sem cadastrar palavras do caso concreto.
        _FUNCAO = ("que", "eu", "vou", "quero", "queria", "não", "nao",
                   "isso", "esse", "essa", "isto", "este", "esta",
                   "porque", "pois", "mas", "então", "entao", "aí", "ai",
                   "olha", "peraí", "perai", "pera", "calma", "gente")
        if 1 <= len(palavras) <= 4 \
                and "," not in txt \
                and palavras[0].lower() not in _FUNCAO \
                and not any(re.search(r"\d", w) for w in palavras) \
                and palavras[0].lower() not in _LOCAL_EXCLUSOES \
                and txt not in ("sim", "sim sim", "não", "nao", "certo", "ok",
                                "beleza", "tá", "ta", "show", "evento", "festa",
                                "isso", "isto", "esse", "essa", "este", "esta",
                                "isso mesmo", "isso aí", "isso ai", "pode ser",
                                "exatamente", "é esse", "e esse") \
                and not any(w in ("dia", "horas", "hora", "pessoas", "gente",
                                  "sei", "não", "nao", "isso", "isto", "esse",
                                  "essa", "este", "esta", "sim") for w in palavras):
            out["local"] = txt.title()
            out["local_texto_original"] = texto.strip()

    # V2.2.4 — cidade NÃO é estabelecimento: se o "local" extraído é só
    # o nome da cidade (teste 2: "Camaragibe" apresentada como espaço;
    # teste 3: "Ipojuca" substituiu a Praia de Muro Alto), descarta o
    # local e fica só a cidade.
    if "local" in out and "cidade" in out:
        if _normalizar(out["local"]) == _normalizar(out["cidade"]):
            del out["local"]

    # V2.2.5 — tipo genérico de espaço NUNCA é um local (itens 05/12,
    # Bug 7): "salão de festas" / "sítio" / "buffet" sozinhos não nomeiam
    # um estabelecimento — uma busca por eles devolveria um lugar
    # arbitrário (foi o Bug 7: "salão de festas" → "Salão de Festa Bela
    # Vista"). Vale em QUALQUER contexto (inclusive na pergunta de local
    # e na de formação: sem nome, a Renata pede o nome/cidade/bairro em
    # vez de buscar um tipo). Quando a pergunta é de ambiente, o tipo
    # vira ambiente_tipo e o local atual é preservado. Com marcador de
    # mudança ("mudou", "agora é", "vai ser no/na", "trocou") E nome
    # próprio ("Ballroom"), o local novo vale e a localização é reaberta
    # — o nome próprio não é genérico, então passa por aqui.
    if "local" in out and _local_generico(out["local"]):
        if pergunta == "ambiente" and "ambiente_tipo" not in out:
            out["ambiente_tipo"] = (
                _tipo_espaco_de_texto(t) or out["local"].title())
        del out["local"]

    # --- nome do cliente ---
    m = re.search(r"meu nome é ([a-zà-ú ]+?)(?:,|\.|$)", t)
    if m:
        out["nome"] = m.group(1).strip().title()
    else:
        m = re.search(r"\bsou (?:o|a) ([a-zà-ú]+)", t)
        if m:
            out["nome"] = m.group(1).strip().title()

    # --- gênero do cliente (V2.3.3+): só com evidência — autodeclaração
    # na mensagem ou nome claramente feminino/masculino. Sem evidência,
    # o campo não entra e o vocativo fica neutro.
    _genero = _genero_autodeclarado(t) or _genero_do_nome(out.get("nome"))
    if _genero:
        out["genero"] = _genero

    # --- já conhece? ---
    # V2.3.4: negação primeiro — "não conheço o trabalho" casava com
    # "conheço o trabalho" e virava ja_conhece=True.
    if re.search(r"não conheço|nao conheco|conhecendo agora|não conhecia|nao conhecia", t):
        out["ja_conhece"] = False
    elif re.search(r"já conheço|ja conheco|conheço vocês|conheco voces|conheço o trabalho", t):
        out["ja_conhece"] = True

    # --- intenções especiais ---
    if re.search(r"desconto|abaixar o preço|preço menor|valor menor", t):
        out["pede_desconto"] = True
    if re.search(r"atendimento humano|falar com (uma )?pessoa|falar com alguém|falar com alguem|falar (direto )?com o alex|chama(r)? o alex|(me )?passa pro alex|falar com o produtor", t):
        out["pede_humano"] = True
    if _desistencia_texto(t):
        out["desiste"] = True
    elif _frustracao_texto(t):
        # Frustração sem desistência: oferece humano, não encerra.
        out["frustracao"] = True
    if re.search(r"\bdemora(ndo)? (demais|muito)\b|\bquero resolver "
                 r"logo\b|\bcom urgencia\b|\bmuito urgente\b", t):
        # Impaciência: responde e segue a qualificação (não silencia
        # nem oferece humano por qualquer pressa).
        out["impaciencia"] = True
    if re.search(r"quanto (vocês )?pagam|quanto custa (pra vocês|para vocês)|custo de vocês|margem|lucro de vocês|quanto (o|a) (tecladista|baterista|guitarrista) (ganha|recebe)", t):
        out["pede_info_confidencial"] = True
    # Correção 11/12/2026 (bug do print 01:31): "quero saber de valores" e
    # "ver os valores para um evento dia 01/02" NÃO eram detectados como
    # pergunta de preço — o extrair() devolvia {} para a primeira e só a
    # data para a segunda — e o cliente ficava em silêncio na etapa 2.
    # "valor(es)/preço/quanto/custa/cobram/orçamento" agora contam como
    # pergunta de preço, sem enviar valores (a Renata nunca negocia preço).
    if re.search(r"quanto custa|qual o (cachê|cache|preço|preco|valor)|"
                 r"quanto vocês cobram|valor(es)?|preço|preco|"
                 r"\bquanto\b|custa(m)?|cobram|orçamento|orcamento", t):
        out["pergunta_preco"] = True
    # V2.3 — intenção de show ("quero um show") é informação útil: a
    # saudação vai junto com o trio data+local+horário no mesmo turno.
    if re.search(r"\b(show|contratar|contrata|banda|apresentação|"
                 r"apresentacao)\b", t):
        out["intencao_show"] = True
    if re.search(r"não sei|nao sei|indeciso|indecisa|não tenho ideia|nao tenho ideia", t) and ("formação" in t or "formacao" in t or "integrantes" in t):
        out["indeciso_formacao"] = True
    if _intencao_contratacao_alta_texto(t):
        out["intencao_contratacao_alta"] = True
    # RENATA V2 — confirmação de contratação ("tá fechado!", "fechamos",
    # "vamos fechar", "contratado"). "Fechado" sozinho NÃO conta: é a
    # resposta de ambiente ("ambiente fechado"). "Quero contratar" também
    # não conta: é intenção, não confirmação.
    # CORREÇÃO GAP-13 (11/12/2026): "fechado" solto no meio de uma mensagem
    # combinada ("não tem som, fechado, 50 pessoas") descreve o AMBIENTE,
    # não confirma contratação — o falso positivo mandava MSG_AGUARDANDO_
    # CONTRATO e travava a qualificação antes de registrar os dados.
    # Regra: "fechado" só confirma (a) com verbo de confirmação ("tá
    # fechado", "fechamos", "vamos fechar", "contratado") ou (b) como
    # mensagem INTEIRA com exclamação/ponto ("Fechado!"). "Fechado," com
    # vírgula no meio da mensagem é ambiente, não confirmação — e
    # "fechado" sem pontuação é a resposta da pergunta de ambiente.
    if re.search(r"\bfechamos\b|\bcontratad[oa]\b|\bvamos fechar\b|"
                 r"\bpode fechar\b|"
                 r"\b(tá|ta|então|entao|beleza)\s+fechad[oa]\b|"
                 r"^\s*fechad[oa]\s*[!.]", t):
        out["confirma_contratacao"] = True

    # RENATA V2.1 — "não sei" por campo: marca o campo como indefinido pelo
    # cliente (INDEFINIDO_PELO_CLIENTE) em vez de travar o atendimento.
    indefinidos = []
    if re.search(r"^\s*ainda não sei\s*[.!?]*$", t) and pergunta in CAMPOS_ESTADO:
        # V2.2.3 — "ainda não sei" PELADO: o campo é o da última pergunta e
        # o estado é A_DEFINIR (o cliente vai definir depois), não
        # INDEFINIDO_PELO_CLIENTE.
        indefinidos.append(pergunta)
        out["a_definir"] = [pergunta]
    else:
        for campo, padrao in _INDEFINIDO_RE:
            if re.search(padrao, t):
                indefinidos.append(campo)
        # V2.2.3 — "ainda não sei (a data...)" = a definir.
        if indefinidos and "ainda não sei" in t:
            out["a_definir"] = list(indefinidos)
    # RENATA V2.2.2 — "não sei" PELADO ("não sei", "não sei ainda"): sem o
    # campo na mensagem, o contexto da ÚLTIMA PERGUNTA decide qual campo o
    # cliente não sabe (prioridade (b) da interpretação contextual). Sem
    # pergunta anterior, não há como saber — não inventa.
    if not indefinidos and pergunta in CAMPOS_ESTADO \
            and re.search(r"não sei|nao sei|não faço ideia|nao faco ideia|"
                          r"não tenho ideia|nao tenho ideia", t):
        indefinidos.append(pergunta)
    if indefinidos:
        out["indefinido"] = indefinidos

    # V2.2.3 — anáforas de confirmação ("essa hora mesmo", "isso mesmo",
    # "pode ser", "esse aí", "exatamente"): a resolução é feita do histórico
    # pelo chamador, conforme a última pergunta — aqui só marca o flag.
    if re.search(r"\bessa hora mesmo\b|\bisso mesmo\b|"
                 r"\b(é|e)\s+(essa|esse)\s+mesm[ao]\b|"
                 r"^\s*(essa|esse)\s+mesm[ao]\s*[.!?]*$|"
                 r"^\s*pode ser\s*[.!?]*$|\bpode ser\s+(esse|essa|isso)\b|"
                 r"\besse aí\b|\bexatamente\b|\bisso aí\b", t):
        out["confirmacao_anaforica"] = True

    # RENATA V2.1 — referência ao histórico ("o mesmo do ano passado"):
    # marca a flag, NUNCA inventa os dados do evento anterior.
    if re.search(r"o mesmo (do|da|de) (ano passado|ano retrasado)|"
                 r"mesmo (do )?ano passado|"
                 r"igual (ao|a|o) (do )?ano passado|"
                 r"como (no|o) ano passado|"
                 r"\bdo ano passado\b", t):
        out["referencia_historico"] = True

    # RENATA V2.1 — resposta vaga ("vou ver com o pessoal", "vou
    # confirmar"): não é desistência nem resposta — o fluxo pergunta de
    # novo (reformulado pelo anti-loop), sem encerrar o atendimento.
    if re.search(r"vou ver (com o pessoal|depois)|vou confirmar|"
                 r"vou pensar|deixa eu ver|vou falar com (minha|meu|a|o|os|as) ",
                 t):
        out["resposta_vaga"] = True

    # V2.2.5 — ocasião em TEXTO LIVRE (item 09, Bug 5): a ocasião não
    # precisa estar no catálogo para ser registrada. Roda por ÚLTIMO
    # (depois de todas as extrações): só quando nenhum código conhecido
    # casou e a mensagem NÃO trouxe nenhum outro dado (data, horário,
    # local, público, formação...). Vale na pergunta de tipo E como
    # resposta tardia ("é uma despedida de solteira" dita depois, quando
    # a pergunta já mudou — a declaração "é uma/um ..." identifica a
    # ocasião em qualquer contexto). Preserva a ocasião informada (texto
    # original) e classifica como "Evento particular" (categoria
    # "outros") — nunca inventa uma categoria nem descarta a resposta.
    # O vídeo, nesse caso, é o geral de performance (banda_completa);
    # NUNCA a Retrospectiva 2025.
    # Ex.: "é uma despedida de solteira" →
    # {"ocasiao_informada": "Despedida de solteira",
    #  "categoria_comercial": "Evento particular"}.
    if "tipo_evento" not in out and not out.get("tipo_ambiguo") \
            and (pergunta == "tipo_evento"
                 or re.match(r"^\s*(é|e)\s+(uma?|a|o)\s+\S", t)) \
            and not any(k in out for k in (
                "data", "data_indefinida", "data_parcial", "horario",
                "duracao", "duracao_acima", "tempo_ambiguo", "local",
                "cidade", "bairro", "endereco", "local_regiao",
                "publico", "estilos", "integrantes",
                "formacao_preferencia", "som_no_local", "ambiente",
                "nome", "pergunta_preco", "em_casa", "indefinido",
                "a_definir", "resposta_vaga", "desiste", "pede_humano")):
        limpo = t.strip()
        for _ in range(3):
            limpo = re.sub(r"^(é|e|só|so|uma|um|a|o|vai ser)\s+", "", limpo)
        limpo = re.sub(r"\s*[.!?]+\s*$", "", limpo).strip()
        # Negação/afirmação pelada ("não não", "sim sim") NÃO é ocasião;
        # nem "festa"/"show"/"evento"/"casa" (genéricos, não ocasião);
        # nem confirmação de LOCAL ("vai ser aqui mesmo", "é aqui mesmo",
        # "nesse local") — isso é lugar, não ocasião.
        palavras_limpo = limpo.split()
        if limpo and 1 <= len(palavras_limpo) <= 6 \
                and not all(w in ("não", "nao", "sim", "é", "e", "tá",
                                  "ta", "ok", "beleza", "certo")
                            for w in palavras_limpo) \
                and palavras_limpo[0] not in ("festa", "show", "evento",
                                              "casa") \
                and not palavras_limpo[0][0].isdigit() \
                and not re.search(r"\b(hora|horas|horinha|horinhas|"
                                  r"minutos?)\b", limpo) \
                and not re.search(r"\b(aqui mesmo|aqui|nesse local|"
                                  r"nesse lugar|no local|em casa|na casa|"
                                  r"lá|la|isso|esse|essa|isto|este|esta)\b",
                                  limpo) \
                and limpo not in (
                    "não sei", "nao sei", "tanto faz", "qualquer um",
                    "qualquer uma", "surpresa", "não", "nao", "sim",
                    "sei lá", "sei la", "não sei ainda", "nao sei ainda",
                    "ainda não sei", "ainda nao sei", "deixa pra lá",
                    "deixa pra la", "festa", "evento", "show",
                    "aqui", "aqui mesmo", "isso", "esse", "essa",
                    "isto", "este", "esta", "oi", "olá", "ola", "aí",
                    "ai", "e aí", "e ai"):
            out["tipo_evento"] = "outros"
            out["ocasiao_informada"] = limpo[:1].upper() + limpo[1:]
            out["categoria_comercial"] = "Evento particular"
    if out.get("referencia_passado") and out.get("tipo_evento") \
            and not re.search(
                r"\b(outro|outra|novo|nova|quero|contratar|orçamento|"
                r"orcamento)\b[^.!?]{0,35}\b(casamento|aniversário|"
                r"aniversario|festa|evento|show)\b", t):
        # A ocasião citada é a do evento passado, não a da nova
        # contratação.
        out.pop("tipo_evento", None)
    # V2.3.1 — proteção geral anti-contaminação (P0 do parecer):
    # mensagem de desistência NÃO altera campo nenhum do evento.
    # Sem evidência de dado, nada é gravado — foi assim que
    # "que ia burra, desisto" virou "Local: Que la Burra, Desisto".
    if out.get("desiste"):
        out = {k: v for k, v in out.items()
               if k in ("desiste", "pergunta_preco")}
    return out


# ---------------------------------------------------------------------------
# Consulta de disponibilidade (seção 5, etapa 04)
# ---------------------------------------------------------------------------
def consultar_disponibilidade(data, eventos=None, agenda_ok=True,
                              horario=None, duracao_horas=None,
                              genero=None):
    """data: 'DD/MM/AAAA'. eventos: lista de compromissos na data (cada um com
    'titulo', 'inicio', 'fim', 'local'). agenda_ok=False simula agenda
    inacessível. NUNCA confirma disponibilidade nem reserva data.
    V2.2.3 — com horário+duração do novo evento, avalia o INTERVALO (não
    só o dia): sem sobreposição e com folga de 2h → "livre"; sobreposição
    ou folga curta → "conflito" (decisão da produção). Sem horário/duração,
    qualquer evento no dia é "conflito" (comportamento V2.1 preservado)."""
    if not agenda_ok:
        # RENATA V2.1: agenda indisponível NÃO usa mais MSG_DISP_SEM_AGENDA
        # ("encaminhar" é só para a transferência efetiva ao Alex). Situação
        # PENDENTE_PRODUCAO + mensagem neutra; a qualificação continua e a
        # pendência vai para a ficha.
        return {"situacao": "PENDENTE_PRODUCAO", "mensagem": MSG_AGENDA_PENDENTE,
                "eventos": [], "conflito": None}
    eventos = eventos or []
    if not eventos:
        return {"situacao": "livre", "mensagem": MSG_DISP_LIVRE,
                "eventos": [], "conflito": None}
    desc = "; ".join(
        "%s (%s–%s, %s)" % (e.get("titulo", "?"), e.get("inicio", "?"),
                            e.get("fim", "?"), e.get("local", "local não informado"))
        for e in eventos)
    if horario and duracao_horas:
        # V2.2.3 — avaliação por intervalo (momento 2 da Agenda).
        try:
            h, m = (int(x) for x in str(horario).split(":"))
            ini = h * 60 + m
            fim = ini + int(round(float(duracao_horas) * 60))
        except (ValueError, TypeError):
            return {"situacao": "conflito", "mensagem": msg_disp_conflito(genero),
                    "eventos": eventos,
                    "conflito": "Compromisso(s) na mesma data: %s. Encaminhar ao Adilson." % desc}
        for e in eventos:
            try:
                eh, em = (int(x) for x in str(e.get("inicio", "")).split(":"))
                fh, fm = (int(x) for x in str(e.get("fim", "")).split(":"))
            except (ValueError, TypeError, AttributeError):
                return {"situacao": "conflito", "mensagem": msg_disp_conflito(genero),
                        "eventos": eventos,
                        "conflito": "Compromisso(s) na mesma data: %s. Encaminhar ao Adilson." % desc}
            eini, efim = eh * 60 + em, fh * 60 + fm
            if ini < efim and fim > eini:
                return {"situacao": "conflito", "mensagem": msg_disp_conflito(genero),
                        "eventos": eventos,
                        "conflito": "Horário ocupado: %s. Encaminhar ao Adilson." % desc}
            folga = min(abs(ini - efim), abs(eini - fim))
            if folga < 2 * 60:
                return {"situacao": "conflito", "mensagem": msg_disp_conflito(genero),
                        "eventos": eventos,
                        "conflito": "Folga curta entre shows (%s). Encaminhar ao Adilson." % desc}
        return {"situacao": "livre", "mensagem": MSG_DISP_LIVRE,
                "eventos": eventos, "conflito": None}
    return {"situacao": "conflito", "mensagem": msg_disp_conflito(genero),
            "eventos": eventos,
            "conflito": "Compromisso(s) na mesma data: %s. Encaminhar ao Adilson." % desc}


def consultar_agenda_google(data):
    """Integração real (leitura) com o Google Agenda de shows (AGENDA DF).
    Retorna (eventos, agenda_ok). data: 'DD/MM/AAAA'."""
    try:
        dia, mes, ano = data.split("/")
        tmin = "%s-%s-%sT00:00:00-03:00" % (ano, mes, dia)
        tmax = "%s-%s-%sT00:00:00-03:00" % (
            ano, mes, str(int(dia) + 1).zfill(2))
        params = json.dumps({"calendarId": AGENDA_SHOWS_ID, "timeMin": tmin,
                             "timeMax": tmax, "singleEvents": True,
                             "orderBy": "startTime"})
        r = subprocess.run(
            ["/opt/hatch/bin/hatch_gws_cli", "calendar", "events", "list",
             "--params", params],
            capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            return [], False
        dados = json.loads(r.stdout)
        eventos = []
        for e in dados.get("items", []):
            eventos.append({
                "titulo": e.get("summary", "?"),
                "inicio": (e.get("event_starts_at") or {}).get("user_local", "?"),
                "fim": (e.get("event_ends_at") or {}).get("user_local", "?"),
                "local": e.get("location") or "local não informado",
            })
        return eventos, True
    except Exception:
        return [], False


# ---------------------------------------------------------------------------
# Ficha comercial (seção 8) — interna, vai para o Alex
# ---------------------------------------------------------------------------
def gerar_ficha(estado, para_chat=False, oportunidade=None):
    """Gera a ficha comercial consolidada.
    - para_chat=False (padrão): ficha INTERNA completa — fica registrada
      no estado, NUNCA vai para o chat do cliente.
    - para_chat=True: versão postada NO MESMO CHAT do cliente para o Alex ler
      (esclarecimento do Adilson, 10/12/2026).
    - oportunidade: dict (ou id) da oportunidade a fichar. Padrão: a
      oportunidade ativa do contato (RENATA V2 — memória por evento). Os
      campos do evento da oportunidade indicada sobrepõem os do estado.
    RENATA V2.2 (11/12/2026): a ficha NÃO traz mais nenhuma referência de
    valores — as tabelas de preços foram removidas do contexto da Renata
    (decisão do Adilson: só o Alex trata de valores). Não há mais linha
    de "Referência interna de cachê" em nenhuma das duas versões."""
    eff = dict(estado)
    opp = None
    if oportunidade is not None:
        if isinstance(oportunidade, dict):
            opp = oportunidade
        elif isinstance(oportunidade, int):
            for o in estado.get("oportunidades") or []:
                if o.get("id") == oportunidade:
                    opp = o
                    break
    elif estado.get("oportunidades") and estado.get("oportunidade_ativa") is not None:
        for o in estado["oportunidades"]:
            if o.get("id") == estado["oportunidade_ativa"]:
                opp = o
                break
    if opp:
        dados = opp.get("dados") if isinstance(opp.get("dados"), dict) else opp
        for k, v in dados.items():
            if k in ("id", "status"):
                continue
            if v is not None and v != [] and v != "":
                eff[k] = v
    # RENATA V2.2: sem referência de valores — as tabelas de preços foram
    # removidas (decisão do Adilson: só o Alex trata de valores).
    som = eff.get("avaliacao_som") or {}
    # RENATA V2.1 — a ficha mostra local/cidade/bairro/endereço SEPARADOS
    # (antes o endereço completo nem aparecia) e marca valores aproximados.
    ce = eff.get("campo_estado") or {}
    horario_txt = eff.get("horario") or "não informado"
    if eff.get("horario") and ce.get("horario") == "APROXIMADO":
        horario_txt += " (aproximado)"
    publico_txt = eff.get("publico") or "não informado"
    if eff.get("publico") is not None and ce.get("publico") == "APROXIMADO":
        publico_txt = "%s (aproximado)" % eff["publico"]
    # V2.2.3 — término calculado (GAP-3): cruza a meia-noite ou aproximado.
    termino_txt = eff.get("termino") or "não informado"
    if eff.get("termino"):
        if eff.get("termino_dia_seguinte"):
            termino_txt += " (dia seguinte)"
        elif eff.get("termino_aproximado"):
            termino_txt += " (aproximado)"
    # V2.2.3 — instrumentos sugeridos (ex.: sanfona) aparecem na ficha
    # interna como SUGERIDOS, não como escolhidos.
    instrumentos_txt = ", ".join(eff.get("instrumentos_adicionais") or []) or "nenhum"
    if eff.get("instrumentos_sugeridos"):
        instrumentos_txt += " (sugerido, não confirmado: %s)" % ", ".join(
            eff["instrumentos_sugeridos"])
    # V2.2.5 — formação na ficha interna (item 07): a preferência
    # ("Completa"/"Compacta") sem nº de integrantes definido NÃO pode
    # sumir da ficha do Alex — era o bug 3/3 respondidas, 0/3 na ficha.
    # O resumo já mostrava; a ficha dizia "não definida".
    if eff.get("formacao_fora_do_padrao"):
        integrantes_txt = (
            "não confirmada (preferência fora do padrão: %s — "
            "alinhar com Alex)" % (
                eff.get("formacao_preferencia_solicitada") or "a definir"))
    elif eff.get("preferencia_economica") \
            and not eff.get("formacao_preferencia"):
        integrantes_txt = (
            "não confirmada (preferência econômica: %s — alinhar "
            "com Alex)" % (
                eff.get("formacao_preferencia_solicitada")
                or "opção mais econômica possível"))
    elif eff.get("integrantes"):
        integrantes_txt = str(eff["integrantes"])
        if eff.get("preferencia_economica"):
            integrantes_txt += " (preferência econômica registrada)"
    elif eff.get("formacao_preferencia") == "completa":
        integrantes_txt = "não definida (preferência: completa)"
    elif eff.get("formacao_preferencia") == "compacta":
        integrantes_txt = "não definida (preferência: compacta)"
    else:
        integrantes_txt = "não definida"
    # V2.2.5 — ocasião livre: a ficha mostra a ocasião informada
    # ("Despedida de solteira") quando o tipo é "outros"; para os tipos
    # conhecidos a ficha mantém o CÓDIGO ("casamento", "aniversario") —
    # o rótulo capitalizado quebrava o teste 18 (substring minúscula).
    if eff.get("tipo_evento") == "outros" and eff.get("ocasiao_informada"):
        tipo_txt = eff["ocasiao_informada"]
    else:
        tipo_txt = eff.get("tipo_evento") or "não informado"
    ambiente_txt = eff.get("ambiente") or "não informado"
    if eff.get("ambiente_tipo"):
        ambiente_txt += " (%s)" % eff["ambiente_tipo"]
    return (
        "🎤 NOVO LEAD — DI FERNANDEZ\n"
        "DADOS DO CLIENTE — Nome: %(nome)s / WhatsApp: %(contato)s / Origem: %(origem)s / "
        "Já conhece o artista: %(conhece)s\n"
        "DADOS DO EVENTO — Tipo: %(tipo)s / Data: %(data)s / Cidade: %(cidade)s / "
        "Bairro: %(bairro)s / Local: %(local)s / Endereço: %(endereco)s / "
        "Horário previsto: %(horario)s / "
        "Duração: %(duracao)s / Término previsto: %(termino)s\n"
        "ESTRUTURA — Público estimado: %(publico)s / Ambiente: %(ambiente)s / "
        "Som no local: %(som)s / Necessidade de terceirização: %(terceirizacao)s\n"
        "SHOW — Estilos solicitados: %(estilos)s / Quantidade de integrantes: %(integrantes)s / "
        "Instrumentos adicionais: %(instrumentos)s / Vídeos enviados: %(videos)s\n"
        "AVALIAÇÃO INTERNA — Situação na agenda: %(agenda)s / Possível conflito: %(conflito)s / "
        "Informações pendentes: %(pendencias)s / "
        "Observações: %(obs)s\n"
        "STATUS: Aguardando produtor Alex."
    ) % {
        "nome": eff.get("nome") or "não informado",
        "contato": eff.get("contato") or "não informado",
        "origem": eff.get("origem") or "não informada",
        "conhece": ("sim" if eff.get("ja_conhece") else
                    ("não" if eff.get("ja_conhece") is False else "não informado")),
        "tipo": tipo_txt,
        "data": eff.get("data") or ("indefinida" if eff.get("data_indefinida") else "não informada"),
        "cidade": eff.get("cidade") or "não informada",
        "bairro": eff.get("bairro") or "não informado",
        "local": eff.get("local") or "não informado",
        "endereco": eff.get("endereco") or "não informado",
        "horario": horario_txt,
        "duracao": eff.get("duracao") or "não informada",
        "termino": termino_txt,
        "publico": publico_txt,
        "ambiente": ambiente_txt,
        "som": eff.get("som_no_local") or "não informado",
        "terceirizacao": som.get("acao") or "não avaliada",
        "estilos": ", ".join(eff.get("estilos") or []) or "não informados",
        "integrantes": integrantes_txt,
        "instrumentos": instrumentos_txt,
        "videos": ", ".join(v["id"] for v in eff.get("videos_enviados") or []) or "nenhum",
        "agenda": eff.get("situacao_agenda") or "não consultada",
        "conflito": eff.get("conflito") or "nenhum",
        "pendencias": ", ".join(eff.get("pendencias") or []) or "nenhuma",
        "obs": eff.get("observacoes") or "—",
    }


# ---------------------------------------------------------------------------
# RENATA V2.2.3 — "RESUMO DO SEU EVENTO" (decisão do marketing, 11/12/2026).
# Substitui a ficha NOVO LEAD no chat do cliente: o resumo vai NO PRÓPRIO
# CHAT do cliente, em até 3 seções (📅 Sobre o evento, 📍 Local e estrutura,
# 🎶 Sobre o show), tamanho DINÂMICO (campos desconhecidos são omitidos),
# sem nenhum jargão interno (lead, status, pendências, logs, estados
# técnicos, avaliação da Agenda), sem valores, sem confirmação definitiva
# de contratação. A ficha interna completa (gerar_ficha) continua no
# sistema, para o Alex. Abertura e encerramento personalizados por ocasião.
# ---------------------------------------------------------------------------
# Rótulos públicos para os códigos de tipo de evento e estilos.
TIPOS_ROTULO = {
    "aniversario": "Aniversário", "casamento": "Casamento",
    "confraternizacao": "Confraternização", "corporativo": "Corporativo",
    "formatura": "Formatura", "quinze_anos": "15 anos",
    "reveillon": "Réveillon", "sao_joao": "São João",
    "prefeitura": "Evento de prefeitura", "bar": "Bar/Restaurante",
    # V2.2.5 — ocasião livre: o rótulo comercial é "Evento particular";
    # o resumo mostra a ocasião informada (ex.: "Despedida de solteira").
    "outros": "Evento particular",
}
ESTILOS_ROTULO = {
    "sertanejo": "Sertanejo", "forro": "Forró", "forró": "Forró",
    "brega": "Brega", "axe": "Axé", "axé": "Axé", "pagode": "Pagode",
    "rock": "Rock", "mpb": "MPB", "samba": "Samba", "gospel": "Gospel",
    "eletronica": "Eletrônica",
}


def _resumo_horario(eff):
    """Linha de horário do resumo: início+duração+término, com os
    qualificadores naturais ("Por volta das", "(aproximado)",
    "(a confirmar)"). Devolve None quando nada foi informado."""
    horario = eff.get("horario")
    duracao = eff.get("duracao")
    termino = eff.get("termino")
    if not horario and not duracao:
        return None
    ce = eff.get("campo_estado") or {}
    if horario and duracao and termino:
        if ce.get("horario") == "APROXIMADO":
            txt = "Por volta das %s, %s de show" % (
                _formatar_hora_curta(horario), _duracao_texto(duracao))
            txt += "; término por volta das %s" % _formatar_hora_curta(termino)
            return txt
        return "%s às %s, %s de show" % (
            _formatar_hora_curta(horario), _formatar_hora_curta(termino),
            _duracao_texto(duracao))
    if horario:
        prefixo = "Por volta das " if ce.get("horario") == "APROXIMADO" \
            else "Às "
        txt = prefixo + _formatar_hora_curta(horario)
        if duracao:
            txt += " (%s de show)" % _duracao_texto(duracao)
        return txt
    return "%s de show" % _duracao_texto(duracao)


def _formatar_hora_curta(hhmm):
    """'17:30' → '17h30'; '20:00' → '20h'."""
    try:
        h, m = hhmm.split(":")
        return "%sh" % int(h) if int(m) == 0 else "%sh%s" % (int(h), m)
    except (ValueError, AttributeError):
        return hhmm


def _duracao_texto(duracao):
    """V2.3.4 (marketing 12/12): duração formatada curta — '1h',
    '1h30', '2h', '2h30', '3h'. Nunca '1 e meia hora(s)' (formato
    interno de estado) na mensagem ao cliente."""
    if not duracao:
        return ""
    horas = _duracao_horas(duracao)
    if horas:
        total = int(round(horas * 60))
        if total % 60 == 0:
            return "%dh" % (total // 60)
        return "%dh%02d" % (total // 60, total % 60)
    m = re.match(r"(\d+)\s*minutos", duracao)
    if m:
        n = int(m.group(1))
        return "%dh%02d" % (n // 60, n % 60) if n >= 60 else "%d minutos" % n
    return duracao


def _resumo_abertura(tipo_evento, est=None):
    aberturas = {
        "casamento": "Pronto! Juntei tudo que a gente conversou 😊",
        "aniversario": "Showw! Juntei tudo pra preparar um show com a cara de vocês 😊",
        "confraternizacao": "Showw%s! Juntei tudo que a gente conversou 😊" % _voc(est),
        "corporativo": "Pronto! Juntei todas as informações do evento 😊",
        "quinze_anos": "Showw! Juntei tudo pra deixar essa noite inesquecível 😊",
        "sao_joao": "Showw! Juntei tudo pra preparar um São João com a cara de vocês 😊",
    }
    return aberturas.get(tipo_evento,
                         "Pronto! Juntei tudo que a gente conversou 😊")


def _resumo_encerramento(tipo_evento):
    encerramentos = {
        "casamento": "Agora o Alex continua contigo e monta a proposta pra esse dia especial 💙",
        "aniversario": "Agora o Alex continua contigo e monta a proposta. Vai ser massa essa festa! 💙",
        "confraternizacao": "Agora o Alex continua contigo e monta a proposta. Vai ser massa essa confra! 💙",
        "corporativo": "Agora o Alex continua com vocês e monta a proposta 💙",
        "quinze_anos": "Agora o Alex continua contigo e monta a proposta. Vai ser massa essa noite! 💙",
        "sao_joao": "Agora o Alex continua com vocês e monta a proposta. Vai ser massa esse São João! 💙",
    }
    return encerramentos.get(
        tipo_evento,
        "Agora o Alex continua contigo e monta a proposta 💙")


def gerar_resumo(estado, oportunidade=None):
    """RESUMO DO SEU EVENTO — versão pública, enviada no chat do cliente.
    Só o que foi informado/confimado, organizado em até 3 seções dinâmicas.
    PROIBIDO aqui: jargão interno, valores, confirmação de contratação."""
    eff = dict(estado)
    opp = None
    if oportunidade is not None:
        if isinstance(oportunidade, dict):
            opp = oportunidade
        elif isinstance(oportunidade, int):
            for o in estado.get("oportunidades") or []:
                if o.get("id") == oportunidade:
                    opp = o
                    break
    elif estado.get("oportunidades") and estado.get("oportunidade_ativa") is not None:
        for o in estado["oportunidades"]:
            if o.get("id") == estado["oportunidade_ativa"]:
                opp = o
                break
    if opp:
        dados = opp.get("dados") if isinstance(opp.get("dados"), dict) else opp
        for k, v in dados.items():
            if k in ("id", "status"):
                continue
            if v is not None and v != [] and v != "":
                eff[k] = v
    tipo = eff.get("tipo_evento")
    ce = eff.get("campo_estado") or {}
    linhas = [_resumo_abertura(tipo, estado), "", "RESUMO DO SEU EVENTO"]

    # 📅 Sobre o evento
    secao = []
    if tipo:
        # V2.2.5 — ocasião livre: mostra a ocasião informada pelo
        # cliente ("Despedida de solteira"), não o código "outros".
        secao.append("Ocasião: %s" % (
            eff.get("ocasiao_informada")
            or TIPOS_ROTULO.get(tipo, tipo)))
    if eff.get("data"):
        secao.append("Data: %s" % eff["data"])
    # V2.2.4 — data parcial: o dia foi informado, o mês ainda não.
    # O resumo mostra a parte recebida, nunca uma data inventada.
    # V2.2.5 — crash latente: data_parcial existe no estado com valor
    # None — `.get("data_parcial", {})` devolvia None e `.get("dia")`
    # levantava AttributeError quando o cliente chegava ao resumo sem
    # data nenhuma (o resumo quebrava e nada era enviado).
    elif (eff.get("data_parcial") or {}).get("dia"):
        secao.append("Data: dia %d (mês a confirmar)"
                     % eff["data_parcial"]["dia"])
    horario_txt = _resumo_horario(eff)
    if horario_txt:
        secao.append("Horário: %s" % horario_txt)
    if eff.get("publico") is not None:
        if eff.get("publico_maximo"):
            secao.append("Público: Até %s pessoas" % eff["publico"])
        elif ce.get("publico") == "APROXIMADO":
            secao.append("Público: Cerca de %s pessoas" % eff["publico"])
        else:
            secao.append("Público: %s pessoas" % eff["publico"])
    if secao:
        linhas.append("")
        linhas.append("📅 Sobre o evento:")
        linhas.extend("• %s" % s for s in secao)

    # 📍 Local e estrutura
    secao = []
    local = eff.get("local")
    regiao = eff.get("local_regiao")
    if local:
        if eff.get("local_validado"):
            secao.append("Local: %s" % local)
        elif eff.get("em_casa") and eff.get("local_tipo") == "residencia":
            secao.append("Local: Na sua casa")
        else:
            secao.append("Local: %s (a confirmar)" % local)
    elif regiao:
        # V2.2.4 — região sem estabelecimento: o local fica a confirmar
        # (o estabelecimento dentro da região); a cidade NÃO vira local.
        secao.append("Local: A confirmar")
    # V2.3.2 — UF do resumo vem do estado validado (candidato
    # confirmado), nunca misturar endereço de um estado com região de
    # outro. Sem UF validada, mantém o padrão regional PE.
    _uf_resumo = (eff.get("uf") or "PE").upper()
    if regiao:
        # V2.2.4 — "Região: Muro Alto, Ipojuca – PE" (marketing): a linha
        # de região substitui a linha de cidade (evita duplicar Ipojuca).
        secao.append("Região: %s, %s – %s" % (
            regiao, eff.get("cidade") or "", _uf_resumo))
    elif eff.get("cidade"):
        secao.append("Cidade: %s – %s" % (eff["cidade"], _uf_resumo))
    if eff.get("bairro"):
        secao.append("Bairro: %s" % eff["bairro"])
    # V2.3.4: referência geográfica em linha própria, separada de
    # cidade/bairro e do tipo de espaço (caso Maycon).
    if eff.get("ponto_referencia"):
        secao.append("Ponto de referência: %s"
                     % eff["ponto_referencia"][:1].upper()
                     + eff["ponto_referencia"][1:])
    # V2.2.4 — o endereço só aparece quando há estabelecimento (ou quando
    # não há região): no caso de região, o endereço da praia fica
    # preservado no estado/ficha interna, não no resumo do cliente.
    # V2.3.2 — endereço com UF divergente da cidade/região do resumo
    # nunca aparece (integridade: pendente é melhor que errado).
    _endereco = eff.get("endereco") or ""
    _m_uf_end = re.search(r"(?:,|-)\s*([A-Z]{2})\b", _endereco)
    _endereco_divergente = bool(
        _m_uf_end and _m_uf_end.group(1) != _uf_resumo
        and not eff.get("local_validado"))
    if _endereco and (local or not regiao) and not _endereco_divergente:
        secao.append("Endereço: %s" % _endereco)
    if eff.get("ambiente"):
        secao.append("Ambiente: %s" % (
            "Fechado" if eff["ambiente"] == "fechado" else "Aberto"))
    # V2.2.5 — tipo de espaço informado (ex.: "Salão de festas").
    # V2.3.4: nunca derivado de ponto de referência (a extração já
    # separa) e sem redundância com o nome do local.
    if eff.get("ambiente_tipo") and _normalizar(eff["ambiente_tipo"]) \
            not in _normalizar(local or ""):
        secao.append("Tipo de espaço: %s" % eff["ambiente_tipo"])
    if eff.get("som_no_local") == "sim":
        if ce.get("som_no_local") == "AGUARDANDO_CONFIRMACAO":
            secao.append("Som: O espaço parece já ter estrutura (a confirmar)")
        else:
            secao.append("Som: O espaço já possui estrutura")
    elif eff.get("som_no_local") == "nao":
        secao.append("Som: O local não possui estrutura")
    elif eff.get("som_solicitado") or eff.get("pergunta_som"):
        secao.append("Som: estrutura a alinhar com o Alex, nosso produtor")
    if secao:
        linhas.append("")
        linhas.append("📍 Local e estrutura:")
        linhas.extend("• %s" % s for s in secao)

    # 🎶 Sobre o show
    secao = []
    if eff.get("formacao_fora_do_padrao"):
        solicitada = eff.get("formacao_preferencia_solicitada") \
            or "formato mais intimista"
        secao.append(
            "Formação desejada: %s (preferência a alinhar com o Alex)"
            % (solicitada[:1].upper() + solicitada[1:]))
    elif eff.get("preferencia_economica") \
            and not eff.get("formacao_preferencia"):
        secao.append(
            "Formação desejada: Opção mais econômica possível "
            "(preferência a alinhar com o Alex)")
    elif eff.get("integrantes"):
        n = eff["integrantes"]
        if ce.get("integrantes") == "APROXIMADO":
            secao.append("Formação: Compacta (cerca de %d integrantes)" % n)
        elif n <= 4:
            secao.append("Formação: Compacta")
        elif n >= 6:
            secao.append("Formação: Banda completa")
        else:
            secao.append("Formação: %d integrantes" % n)
    # V2.2.4 — preferência de formação SEM nº de integrantes definido
    # (marketing): "Completa" registra a preferência, não presume 7
    # músicos. Era o bug dos 3 testes ao vivo (3/3 respondidas, 0/3 no
    # resumo): a formação só aparecia quando `integrantes` estava setado.
    elif eff.get("formacao_preferencia") == "completa":
        secao.append("Formação desejada: Completa")
    elif eff.get("formacao_preferencia") == "compacta":
        secao.append("Formação desejada: Compacta" + (
            " (preferência pela opção mais econômica)"
            if eff.get("preferencia_economica") else ""))
    elif eff.get("formacao_pendente_validacao"):
        secao.append("Formação: A definir com o produtor")
    if eff.get("instrumentos_adicionais"):
        secao.append("Instrumentos: %s" % ", ".join(
            eff["instrumentos_adicionais"]))
    if eff.get("estilos"):
        secao.append("Repertório: %s" % ", ".join(
            ESTILOS_ROTULO.get(e, e) for e in eff["estilos"]))
    elif ce.get("estilos") in ("PENDENTE_HUMANO", "INDEFINIDO_PELO_CLIENTE",
                               "A_DEFINIR") \
            or any("estilos" in p for p in (eff.get("pendencias") or [])) \
            or (eff.get("perguntas_repetidas") or {}).get("estilos", 0) > 0:
        # V2.3.2 (parecer do marketing 12/12/2026): estilos perguntados
        # e sem resposta nunca somem silenciosamente do resumo — vira
        # pendência visível pro Alex, sem bloquear o handoff.
        secao.append("Repertório: A definir com o Alex")
    if secao:
        linhas.append("")
        linhas.append("🎶 Sobre o show:")
        linhas.extend("• %s" % s for s in secao)

    linhas.append("")
    linhas.append(_resumo_encerramento(tipo))
    return "\n".join(linhas)


# ---------------------------------------------------------------------------
# RENATA V2.2.3 — ficha estruturada: cada campo com valor + origem + estado,
# para o registro interno (auditoria). Origens: "mensagem" (extraído da
# mensagem do cliente), "contexto" (resolvido do histórico/anafórico),
# "maps" (confirmado via Google Places), "sistema" (derivado/calculado),
# "humano" (informado pelo produtor). Estados: NAO_INFORMADO, IDENTIFICADO,
# APROXIMADO, AGUARDANDO_CONFIRMACAO, CONFIRMADO, A_DEFINIR, NAO_APLICAVEL.
# ---------------------------------------------------------------------------
CAMPOS_FICHA_ESTRUTURADA = [
    ("tipo_evento", "Tipo de evento"), ("data", "Data"),
    ("horario", "Horário"), ("duracao", "Duração"), ("termino", "Término"),
    ("cidade", "Cidade"), ("bairro", "Bairro"), ("local", "Local"),
    ("endereco", "Endereço"), ("publico", "Público estimado"),
    ("ambiente", "Ambiente"), ("som_no_local", "Som no local"),
    ("estilos", "Estilos musicais"), ("integrantes", "Formação"),
    ("instrumentos_adicionais", "Instrumentos adicionais"),
    ("instrumentos_sugeridos", "Instrumentos sugeridos"),
    ("local_tipo", "Tipo de local"),
    # V2.2.4 — preferência de formação (sem presumir integrantes) e
    # região/referência do local (ex.: "Muro Alto").
    ("formacao_preferencia", "Formação desejada"),
    ("formacao_preferencia_solicitada", "Preferência de formação solicitada"),
    ("formacao_fora_do_padrao", "Formação fora do padrão"),
    ("preferencia_economica", "Preferência econômica"),
    ("intencao_contratacao_alta", "Intenção de contratação alta"),
    ("pergunta_som", "Dúvida sobre som"),
    ("local_regiao", "Região do evento"),
    # V2.2.5 — ocasião em texto livre e tipo de espaço.
    ("ocasiao_informada", "Ocasião informada"),
    ("categoria_comercial", "Categoria comercial"),
    ("ambiente_tipo", "Tipo de espaço"),
]


def gerar_ficha_estruturada(estado, oportunidade=None):
    """Devolve dict {campo: {valor, origem, estado}} para o registro interno.
    O estado vem de campo_estado (CONFIRMADO/APROXIMADO/PARCIAL/
    INDEFINIDO_PELO_CLIENTE/PENDENTE_HUMANO) mapeado para o vocabulário de
    integridade; a origem vem de campo_origem (padrão: 'mensagem' quando há
    valor, 'sistema' para derivados como o término)."""
    eff = dict(estado)
    opp = None
    if oportunidade is not None:
        if isinstance(oportunidade, dict):
            opp = oportunidade
        elif isinstance(oportunidade, int):
            for o in estado.get("oportunidades") or []:
                if o.get("id") == oportunidade:
                    opp = o
                    break
    elif estado.get("oportunidades") and estado.get("oportunidade_ativa") is not None:
        for o in estado["oportunidades"]:
            if o.get("id") == estado["oportunidade_ativa"]:
                opp = o
                break
    if opp:
        dados = opp.get("dados") if isinstance(opp.get("dados"), dict) else opp
        for k, v in dados.items():
            if k in ("id", "status"):
                continue
            if v is not None and v != [] and v != "":
                eff[k] = v
    ce = eff.get("campo_estado") or {}
    origem = eff.get("campo_origem") or {}
    mapa_estado = {
        "CONFIRMADO": "CONFIRMADO", "APROXIMADO": "APROXIMADO",
        "PARCIAL": "IDENTIFICADO",
        "INDEFINIDO_PELO_CLIENTE": "A_DEFINIR",
        "PENDENTE_HUMANO": "AGUARDANDO_CONFIRMACAO",
        "AGUARDANDO_CONFIRMACAO": "AGUARDANDO_CONFIRMACAO",
        "A_DEFINIR": "A_DEFINIR", "NAO_APLICAVEL": "NAO_APLICAVEL",
        "IDENTIFICADO": "IDENTIFICADO",
    }
    ficha = {}
    for campo, rotulo in CAMPOS_FICHA_ESTRUTURADA:
        valor = eff.get(campo)
        if campo == "termino" and valor:
            estado_campo = "APROXIMADO" if eff.get("termino_aproximado") \
                else "CONFIRMADO"
            ficha[campo] = {"rotulo": rotulo, "valor": valor,
                            "origem": "sistema", "estado": estado_campo}
            continue
        if campo == "local" and valor and eff.get("local_validado"):
            ficha[campo] = {"rotulo": rotulo, "valor": valor,
                            "origem": "maps", "estado": "CONFIRMADO"}
            continue
        if valor is None or valor == [] or valor == "":
            ficha[campo] = {"rotulo": rotulo, "valor": None,
                            "origem": None, "estado": "NAO_INFORMADO"}
            continue
        estado_campo = mapa_estado.get(ce.get(campo), "IDENTIFICADO")
        ficha[campo] = {"rotulo": rotulo, "valor": valor,
                        "origem": origem.get(campo, "mensagem"),
                        "estado": estado_campo}
    ficha["agenda"] = {
        "rotulo": "Situação na agenda",
        "valor": eff.get("situacao_agenda"),
        "origem": "sistema",
        "estado": ("CONFIRMADO" if eff.get("situacao_agenda")
                   else "NAO_INFORMADO"),
        "preliminar": eff.get("agenda_preliminar"),
        "intervalo": eff.get("agenda_intervalo"),
    }
    ficha["places"] = {
        "rotulo": "Consultas ao Google Places",
        "valor": eff.get("log_places") or [],
        "origem": "sistema",
        "estado": ("CONFIRMADO" if eff.get("local_validado")
                   else "IDENTIFICADO"),
    }
    return ficha


# ---------------------------------------------------------------------------
# Travas comerciais (RENATA V2) — nenhum preço vaza para o cliente
# ---------------------------------------------------------------------------
# Mesma base da lista PREÇOS_PROIBIDOS de testar_cenarios.py, mais o padrão
# genérico de valor monetário. Nenhuma mensagem ao cliente pode conter R$ —
# a ficha (interna ou do chat) também não traz valores (V2.2).
PREÇOS_PROIBIDOS = ["R$", "2.000", "2.300", "2.600", "2.900", "3.200",
                    "2.400", "2.800", "3.600"]
_RE_VALOR = re.compile(r"R\$\s?[\d\.,]+")
_RE_MILHAR = re.compile(r"\b\d{1,3}\.\d{3}\b")  # ex.: 2.000, 3.600


def validar_saida(mensagens, estado=None):
    """Caminho único de saída: varre cada texto a ser enviado ao cliente e
    BLOQUEIA (remove e registra no log) qualquer texto com valor monetário
    (R$, milhares com ponto) ou custo operacional interno. Devolve só as
    mensagens seguras, na mesma ordem."""
    seguras = []
    for msg in mensagens or []:
        if not isinstance(msg, str):
            seguras.append(msg)
            continue
        bloqueado = (
            bool(_RE_VALOR.search(msg))
            or any(p in msg for p in PREÇOS_PROIBIDOS)
            or bool(_RE_MILHAR.search(msg))
        )
        if bloqueado:
            print("[Renata] validar_saida: mensagem BLOQUEADA (valor "
                  "monetário): %r" % msg[:120])
            continue
        seguras.append(msg)
    return seguras


# ---------------------------------------------------------------------------
# Máquina de estados por contato
# ---------------------------------------------------------------------------
# Campos do evento (espelhados entre o nível do estado e a oportunidade
# ativa — RENATA V2, memória por evento).
EVENT_FIELDS = ["data", "data_indefinida", "tipo_evento", "cidade", "bairro",
                "local", "endereco", "horario", "duracao", "termino",
                "som_no_local", "ambiente", "publico", "estilos",
                "integrantes", "instrumentos_adicionais", "situacao_agenda",
                "conflito",
                # V2.2.4 — preferência de formação e região do local.
                "formacao_preferencia", "local_regiao",
                # V2.2.5 — ocasião em texto livre e tipo de espaço.
                "ocasiao_informada", "categoria_comercial",
                "ambiente_tipo",
                # Ajuste fino V2.3 — preferência ≠ confirmação, dúvida
                # de som e intenção alta (sem contratação confirmada).
                "formacao_preferencia_solicitada",
                "formacao_fora_do_padrao", "preferencia_economica",
                "intencao_contratacao_alta", "pergunta_som"]

# RENATA V2.1 — estados por campo (anti-loop + informação parcial).
# NAO_INFORMADO: nada ainda. PARCIAL: informação incompleta/ambígua.
# APROXIMADO: valor estimado pelo cliente ("umas 100", "umas 8 da noite").
# CONFIRMADO: valor exato informado/confirmado. INDEFINIDO_PELO_CLIENTE:
# o cliente disse que não sabe. PENDENTE_HUMANO: 2 perguntas sem avanço —
# a pendência vai para a ficha do Alex, sem travar o atendimento.
CAMPOS_ESTADO = ["nome", "data", "tipo_evento", "cidade", "bairro", "local",
                 "endereco", "horario", "duracao", "publico", "som_no_local",
                 "ambiente", "estilos", "integrantes",
                 # V2.2.4 — preferência de formação e região do local.
                 "formacao_preferencia", "local_regiao",
                 "formacao_preferencia_solicitada"]
ROTULOS_CAMPO = {
    "nome": "nome do cliente", "data": "data do evento",
    "tipo_evento": "tipo de evento", "cidade": "cidade", "bairro": "bairro",
    "cidade_bairro": "cidade/bairro", "local": "local do evento",
    "endereco": "endereço completo", "horario": "horário",
    "duracao": "duração", "publico": "público estimado",
    "som_no_local": "estrutura de som", "ambiente": "ambiente",
    "estilos": "estilos musicais", "integrantes": "formação",
    "local_tipo": "tipo de local",
    "formacao_preferencia": "formação desejada",
    "formacao_preferencia_solicitada": "preferência de formação solicitada",
    "local_regiao": "região do evento",
    "ocasiao_informada": "ocasião informada",
    "categoria_comercial": "categoria comercial",
    "ambiente_tipo": "tipo de espaço",
}


def _estado_campo(est, campo):
    """Estado V2.1 de um campo (NAO_INFORMADO quando ausente)."""
    return (est.get("campo_estado") or {}).get(campo, "NAO_INFORMADO")


def _set_campo_estado(est, campo, valor):
    """Grava o estado de um campo (a pergunta combinada cidade/bairro marca
    os dois campos)."""
    est.setdefault("campo_estado", {})
    if campo == "cidade_bairro":
        est["campo_estado"]["cidade"] = valor
        est["campo_estado"]["bairro"] = valor
        return
    est["campo_estado"][campo] = valor


def _campo_pendente(est, campo):
    """True quando o campo ainda pode ser perguntado: sem valor E sem
    resolução (não é INDEFINIDO_PELO_CLIENTE nem PENDENTE_HUMANO)."""
    valor = est.get(campo)
    if campo in ("estilos", "instrumentos_adicionais"):
        if valor:
            return False
    elif valor is not None:
        return False
    return _estado_campo(est, campo) not in (
        "INDEFINIDO_PELO_CLIENTE", "PENDENTE_HUMANO")


def _falta_localizacao(est):
    """True quando ainda falta cidade/bairro E eles ainda podem ser
    perguntados (um dos dois informado já resolve a localização)."""
    if est.get("cidade") or est.get("bairro"):
        return False
    return (_campo_pendente(est, "cidade")
            or _campo_pendente(est, "bairro"))


# ---------------------------------------------------------------------------
# RENATA V2.2.3 — integridade comercial: invalidação, término, anáfora,
# log de Places.
# ---------------------------------------------------------------------------
_PENDENCIAS_POR_CAMPO = {
    "horario": ["horário — aguardando definição", "horário — a definir"],
    "duracao": ["duração — aguardando definição", "duração — a definir",
                "duração acima de 3h"],
    "som_no_local": ["estrutura de som — aguardando definição",
                     "estrutura de som — aguardando confirmação",
                     "estrutura de som — a definir"],
    "tipo_evento": ["tipo de evento não definido após 2 tentativas",
                    "tipo de evento ambíguo", "tipo de evento — aguardando",
                    "tipo de evento — a definir"],
    "publico": ["público estimado — aguardando definição",
                "público estimado — a definir"],
    "integrantes": ["formação — aguardando definição",
                    "formação — a definir"],
    "data": ["data — aguardando definição", "data — a definir",
             "data do evento — aguardando definição",
             "data do evento — a definir"],
    "local": ["local — aguardando definição", "local — a definir",
              "local do evento — aguardando definição",
              "local do evento — a definir"],
    "cidade": ["cidade/bairro — aguardando definição",
               "cidade/bairro — a definir"],
    "bairro": ["cidade/bairro — aguardando definição",
               "cidade/bairro — a definir"],
    "endereco": ["endereço — aguardando definição",
                 "endereço — a definir",
                 "endereço completo — aguardando definição",
                 "endereço completo — a definir"],
    "estilos": ["estilos musicais — aguardando definição",
                "estilos musicais — a definir"],
    "ambiente": ["ambiente — aguardando definição",
                 "ambiente — a definir"],
}


def _limpar_pendencias_campo(est, campo):
    """Remove as pendências ligadas a um campo que acabou de ser preenchido
    (ou corrigido): pendência é gerada do estado real do campo, nunca fica
    para trás depois que o cliente respondeu."""
    alvos = _PENDENCIAS_POR_CAMPO.get(campo, [])
    if not alvos:
        return
    pendencias = est.get("pendencias") or []
    est["pendencias"] = [
        p for p in pendencias
        if not any(_normalizar(a) in _normalizar(p) for a in alvos)]


def _invalidar_derivados(est, campo):
    """Invalida observações e pendências DERIVADAS de um campo quando ele é
    corrigido (ex.: duração de 8h corrigida para 3h remove a observação
    "Cliente pediu 8 horas de show" e a pendência de exceção)."""
    if campo != "duracao":
        return
    pendencias = est.get("pendencias") or []
    est["pendencias"] = [
        p for p in pendencias
        if "duração acima de 3h" not in _normalizar(p)]
    obs = est.get("observacoes") or ""
    if obs:
        obs = re.sub(
            r"Cliente pediu \d+(?:[.,]\d+)? horas de show \(acima de 3h\)"
            r" — não confirmado\.?\s*",
            "", obs).strip()
        est["observacoes"] = obs or None


# ---------------------------------------------------------------------------
# RENATA V2.2.4 — integridade de localização e verificação do resumo
# ---------------------------------------------------------------------------
def _invalidar_localizacao_maps(est, info=None):
    """Invalida TUDO que veio da validação do Maps quando o cliente corrige
    o local ou a cidade (teste 1 ao vivo, 11/12/2026: a correção "é na
    balrom aqui mesm em recife" não invalidou o endereço do Rio — o resumo
    ficou com cidade Recife e endereço do Rio de Janeiro). Limpa bairro,
    endereço, confirmação anterior e marca a busca como não feita, para o
    fluxo buscar de novo com a cidade corrigida como referência. A região
    (local_regiao) NÃO é invalidada: ela pode continuar valendo (ex.: a
    correção é só do estabelecimento dentro da região). Campos informados
    NA MESMA mensagem (info) são preservados — pertencem ao novo local."""
    info = info or {}
    if "bairro" not in info:
        est["bairro"] = None
        _set_campo_estado(est, "bairro", "NAO_INFORMADO")
    if "endereco" not in info:
        est["endereco"] = None
        _set_campo_estado(est, "endereco", "NAO_INFORMADO")
    est["local_validado"] = False
    est["local_candidato"] = None
    est["local_busca_feita"] = False
    est["local_regiao_validada"] = False
    est["maps_estado"] = "reaberto_correcao"
    # V2.2.4 — a correção zera o contador de rebusca após rejeição: uma
    # nova correção pode gerar uma nova busca.
    est["local_rebusca_apos_rejeicao"] = False


# Palavras que indicam que um resultado do Places é uma REGIÃO ou
# referência geográfica (praia, morro, lagoa...), não o estabelecimento
# do show. Muro Alto é região/referência, não o lugar do show.
_PALAVRAS_REGIAO = (
    "praia", "morro", "lagoa", "parque", "serra", "ilha", "mirante",
    "cachoeira", "reserva", "dunas", "falesia", "falésia",
)


def _eh_resultado_regiao(candidato, est=None):
    """True quando o resultado do Places é uma região/referência (ex.:
    "Praia de Muro Alto"), não o estabelecimento do show. Nesse caso a
    confirmação registra a região e o endereço, mas o local fica a
    confirmar (o estabelecimento dentro da região)."""
    nome = _normalizar((candidato or {}).get("nome", ""))
    if not nome:
        return False
    if any(p in nome for p in _PALAVRAS_REGIAO):
        return True
    regiao = _normalizar((est or {}).get("local_regiao") or "")
    if regiao and nome == regiao:
        return True
    return False


def _nome_mes(numero):
    """Nome do mês em português (1=janeiro ... 12=dezembro)."""
    meses = ["janeiro", "fevereiro", "março", "abril", "maio", "junho",
             "julho", "agosto", "setembro", "outubro", "novembro",
             "dezembro"]
    return meses[(numero - 1) % 12]


_CIDADES_CONHECIDAS_RESUMO = (
    "recife", "camaragibe", "ipojuca", "jaboatão dos guararapes",
    "jaboatao dos guararapes", "olinda", "paulista", "rio de janeiro",
    "são paulo", "sao paulo", "caruaru", "gravatá", "gravata",
    "petrolina", "garanhuns", "vitória de santo antão",
    "vitoria de santo antao",
)


def _verificar_resumo(estado, resumo):
    """Verificação AUTOMÁTICA do resumo antes de gerar (V2.2.4 —
    integridade, não design: o formato visual está aprovado). Compara os
    campos estruturados validados com o texto do resumo e devolve a lista
    de problemas (vazia = íntegro). Checa: data presente (mesmo parcial),
    horário com sua precisão real, duração, formação, som, endereço
    corrigido (resultado anterior descartado), cidade e endereço sem
    contradições, repertório só com preferências informadas, nada interno,
    nunca valores."""
    problemas = []
    texto = _normalizar(resumo or "")
    eff = dict(estado or {})
    # Data: presente (mesmo parcialmente definida).
    if eff.get("data"):
        dia = str(eff["data"])[:2]
        if "data:" not in texto or dia not in texto:
            problemas.append("data informada (%s) ausente do resumo"
                             % eff["data"])
    # V2.2.5 — mesmo crash latente de gerar_resumo: data_parcial None.
    elif (eff.get("data_parcial") or {}).get("dia"):
        if "data:" not in texto or str(eff["data_parcial"]["dia"]) not in texto:
            problemas.append("data parcial (dia %d) ausente do resumo"
                             % eff["data_parcial"]["dia"])
    # V2.2.5 — ocasião livre e tipo de espaço informados não podem
    # sumir do resumo (integridade do item 07, caminho completo).
    if eff.get("ocasiao_informada"):
        if _normalizar(eff["ocasiao_informada"]) not in texto:
            problemas.append("ocasião informada (%s) ausente do resumo"
                             % eff["ocasiao_informada"])
    if eff.get("ambiente_tipo"):
        if "tipo de espaço" not in texto:
            problemas.append("tipo de espaço informado ausente do resumo")
    # Horário com sua precisão real + duração.
    if eff.get("horario"):
        inicio = str(eff["horario"])[:2]
        if "horário:" not in texto or inicio not in texto:
            problemas.append("horário informado (%s) ausente do resumo"
                             % eff["horario"])
    if eff.get("duracao"):
        if "horário:" not in texto:
            problemas.append("duração informada ausente do resumo")
    # Formação escolhida.
    if eff.get("integrantes") or eff.get("formacao_preferencia") \
            or eff.get("formacao_preferencia_solicitada"):
        if "formação" not in texto:
            problemas.append("formação informada ausente do resumo")
    # Som informado ou dúvida registrada para o Alex.
    if eff.get("som_no_local") or eff.get("pergunta_som"):
        if "som:" not in texto:
            problemas.append("som informado ausente do resumo")
    # Cidade e endereço sem contradições: o endereço não pode trazer outra
    # cidade (ex.: cidade Recife com endereço no Rio de Janeiro).
    cidade = _normalizar(eff.get("cidade") or "")
    endereco = _normalizar(eff.get("endereco") or "")
    if cidade and endereco:
        for outra in _CIDADES_CONHECIDAS_RESUMO:
            if outra != cidade and outra in endereco:
                problemas.append(
                    "contradição cidade/endereço: cidade %s com endereço "
                    "em %s" % (eff.get("cidade"), outra.title()))
                break
    # Repertório só com preferências realmente informadas.
    if eff.get("estilos"):
        if "repertório:" not in texto:
            problemas.append("repertório informado ausente do resumo")
        else:
            for estilo in eff["estilos"]:
                if _normalizar(estilo) not in texto:
                    problemas.append("estilo %s ausente do resumo" % estilo)
    elif (eff.get("campo_estado") or {}).get("estilos") in (
            "PENDENTE_HUMANO", "INDEFINIDO_PELO_CLIENTE", "A_DEFINIR"):
        # V2.3.2 — estilos pendentes precisam aparecer como pendência
        # visível, nunca omitidos silenciosamente.
        if "repertório: a definir com o alex" not in texto:
            problemas.append("estilos pendentes omitidos do resumo")
    # V2.3.2 — público no resumo só com origem registrada (campo
    # confirmado/aproximado); número sem origem é invenção.
    if eff.get("publico") is not None and (eff.get("campo_estado") or {}).get(
            "publico") in (None, "NAO_INFORMADO"):
        problemas.append("público sem origem registrada no resumo")
    # Nada interno, nunca valores.
    for proibido in ("lead", "pendência", "pendencia", "aguarando",
                     "confirmado", "nao_informado", "disponibilidade",
                     "conflito", "r$"):
        if proibido in texto:
            problemas.append("termo interno/proibido no resumo: %s" % proibido)
    return problemas


def _comparar_proposta_llm(info, proposta):
    """Compara a proposta do modelo com o resultado determinístico
    (V2.2.4, shadow mode): para cada campo proposto, diz se o
    determinístico concorda (mesmo valor), diverge (valor diferente) ou
    se o modelo preencheu uma lacuna (o determinístico não resolveu)."""
    concorda, diverge, lacuna = [], [], []
    for campo, valor in (proposta or {}).items():
        if campo == "observacao":
            continue
        det = info.get(campo)
        if det is None:
            lacuna.append(campo)
        elif det == valor:
            concorda.append(campo)
        else:
            diverge.append(campo)
    return {"concorda": concorda, "diverge": diverge,
            "lacuna_preenchida": lacuna}
    obs = est.get("observacoes") or ""
    if obs:
        obs = re.sub(
            r"Cliente pediu \d+(?:[.,]\d+)? horas de show \(acima de 3h\)"
            r" — não confirmado\.?\s*",
            "", obs).strip()
        est["observacoes"] = obs or None


def _atualizar_termino(est):
    """Recalcula o término previsto sempre que início ou duração mudam
    (GAP-3). Início aproximado → término aproximado. Evento que cruza a
    meia-noite marca termino_dia_seguinte."""
    horario = est.get("horario")
    duracao = est.get("duracao")
    if not horario or not duracao:
        est["termino"] = None
        est["termino_dia_seguinte"] = False
        est["termino_aproximado"] = False
        return
    try:
        h, m = (int(x) for x in str(horario).split(":"))
        horas = _duracao_horas(duracao)
        if horas is None:
            est["termino"] = None
            est["termino_dia_seguinte"] = False
            est["termino_aproximado"] = False
            return
        total = h * 60 + m + int(round(horas * 60))
        est["termino_dia_seguinte"] = total >= 24 * 60
        total %= 24 * 60
        est["termino"] = "%02d:%02d" % (total // 60, total % 60)
        est["termino_aproximado"] = (
            _estado_campo(est, "horario") == "APROXIMADO")
    except (ValueError, TypeError):
        est["termino"] = None
        est["termino_dia_seguinte"] = False
        est["termino_aproximado"] = False


def _resolver_anafora(est, campo):
    """Resolve uma anáfora de confirmação ("essa hora mesmo", "isso mesmo",
    "pode ser") a partir do histórico: procura o valor do campo nas
    mensagens anteriores do cliente. Retorna (valor, aproximado) ou None."""
    historico = est.get("historico") or []
    mensagens = [h.get("texto", "") for h in historico[:-1]
                 if h.get("de") == "cliente"]
    for texto in reversed(mensagens):
        info = extrair(texto)
        if campo == "horario":
            tempo = _extrair_tempo(_normalizar(texto))
            if tempo.get("horario"):
                return tempo["horario"], bool(tempo.get("horario_aproximado"))
        elif campo in ("duracao", "duracao_acima"):
            tempo = _extrair_tempo(_normalizar(texto))
            if tempo.get("duracao"):
                return tempo["duracao"], False
        elif info.get(campo) is not None:
            return info[campo], bool(info.get(campo + "_aproximado"))
    return None


def _registrar_places(est, registro):
    """Registra uma tentativa (ou não-tentativa) de consulta ao Places no
    estado — texto original, nome extraído, cidade de referência, consulta
    enviada, resultado, confirmação do cliente e motivo para não pesquisar."""
    log = est.setdefault("log_places", [])
    log.append(registro)


def _duracao_horas(duracao):
    """Converte a duração registrada ("2 hora(s)", "2 e meia hora(s)",
    "90 minutos") em horas (float) para avaliar_disponibilidade();
    None sem duração. V2.2.5: "N minutos" também vale (o término de um
    show de 30/90 minutos precisa ser calculado)."""
    if not duracao:
        return None
    m = re.search(r"(\d+)(?:\s*e\s*meia)?\s*hora", str(duracao))
    if not m:
        m_min = re.match(r"(\d+)\s*minutos", str(duracao))
        if not m_min:
            return None
        return int(m_min.group(1)) / 60.0
    val = float(m.group(1))
    if "meia" in str(duracao):
        val += 0.5
    return val


def _calcular_estado_atendimento(est):
    """Mapeia os campos do atendimento para os 6 estados V2 (prioridade:
    bloqueado > humano > concluído > aguardando produtor > aguardando
    cliente > automático)."""
    if est.get("bloqueado"):
        return "BLOQUEADO"
    if est.get("humano_ativo"):
        return "HUMANO_ATIVO"
    if est.get("status") in ("08", "09"):
        return "CONCLUIDO"
    if est.get("encaminhado_alex") or est.get("status") == "05":
        return "AGUARDANDO_PRODUTOR"
    if est.get("etapa") == 99:
        return "CONCLUIDO"
    if est.get("status") == "03":
        return "AGUARDANDO_CLIENTE"
    if est.get("etapa") == 14:
        return "CONCLUIDO"
    return "AUTOMATICO"


def _data_evento_passou(est, agora):
    """True quando a data do evento (DD/MM/AAAA) já passou em relação a
    `agora`. False sem data válida (não inventar)."""
    try:
        d = datetime.strptime(est.get("data") or "", "%d/%m/%Y").date()
    except (ValueError, TypeError):
        return False
    return d < agora.date()


def _sem_resposta_desde_proposta(est, agora):
    """True quando a proposta foi enviada há mais de 24h e o cliente não
    respondeu desde então (ultima_atividade <= proposta_enviada_em).
    proposta_enviada_em é gravado quando a ficha é encaminhada ao produtor
    (a proposta em si é do Alex — a Renata só marca o relógio)."""
    pe = est.get("proposta_enviada_em")
    if not pe:
        return False
    try:
        t_proposta = datetime.fromisoformat(pe)
    except ValueError:
        return False
    if (agora - t_proposta).total_seconds() < 24 * 3600:
        return False
    ult = est.get("ultima_atividade")
    if not ult:
        return True
    try:
        return datetime.fromisoformat(ult) <= t_proposta
    except ValueError:
        return True


def _calcular_estado_comercial(est, agora=None):
    """Mapeia o estado atual para um dos 13 estados comerciais V2
    (marketing, 11/12/2026). Ordem de prioridade: perdido > contratado/
    pós-venda > indisponível > proposta/aguardando decisão > negociação >
    encaminhado > sem retorno/ag. informações > novo contato/qualificação.
    O CRM 01–09 não muda — o estado comercial é derivado dele."""
    agora = agora or datetime.now()
    status = est.get("status")
    if status == "09":
        return ("Perdido por preço" if est.get("motivo_perda") == "preco"
                else "Perdido por outro motivo")
    if status == "08":
        return ("Pós-venda" if _data_evento_passou(est, agora)
                else "Contratado")
    if est.get("indisponivel") or (
            est.get("conflito") and any(
                "indisponibilidade" in p
                for p in (est.get("pendencias") or []))):
        return "Indisponibilidade de agenda"
    if status in ("05", "06"):
        if _sem_resposta_desde_proposta(est, agora):
            return "Aguardando decisão"
        return "Proposta enviada" if status == "06" else "Encaminhado ao produtor"
    if status == "07":
        return "Em negociação"
    if status == "03":
        return ("Sem retorno" if (est.get("followup_estagio") or 0) >= 2
                else "Aguardando informações")
    if status == "01":
        return "Novo contato" if est.get("etapa") == 1 else "Em qualificação"
    return "Em qualificação"


# Temas de PÓS-FECHAMENTO (decisão do Adilson, 11/12/2026 ~02:12): só valem
# quando o contato já tem evento contratado/encaminhado (ver
# _eh_pos_fechamento). Vídeo de PORTFÓLIO durante a qualificação NÃO está
# aqui — continua sendo MSG_VIDEOS, comercial.
_POS_FECHAMENTO_TEMAS = [
    r"v[ií]deo de sauda[cç][aã]o",
    r"v[ií]deo do artista",
    r"v[ií]deo para (o evento|os convidados|a festa|o casamento|o anivers[aá]rio)",
    r"grava(r|m)? um v[ií]deo",
    r"v[ií]deo de boas-vindas",
    r"antecipar (o show|a apresenta[cç][aã]o|o evento)",
    r"adiar (o show|a apresenta[cç][aã]o|o evento)",
    r"mudar (o )?hor[aá]rio",
    r"trocar (o )?hor[aá]rio",
    r"alterar (o )?hor[aá]rio",
    r"ajustar (o )?hor[aá]rio",
    r"mudança de hor[aá]rio",
    r"ajuste de hor[aá]rio",
    r"repert[oó]rio",
    r"playlist",
    r"setlist",
    r"m[uú]sicas do show",
    r"quais m[uú]sicas (v[aã]o tocar|ter[aá]o)",
    r"lista de m[uú]sicas",
    r"comprovante",
    r"pagamento",
    r"\bsinal\b",
    r"paguei",
    r"transferi",
    r"\bpix\b",
]


def _eh_pos_fechamento(texto, est):
    """True quando a mensagem traz um tema de pós-fechamento E o contato já
    tem um evento contratado/encaminhado (status 05/08, encaminhado_alex ou
    oportunidade encaminhada/contratada). Fora desse contexto os mesmos
    temas são comerciais normais (ex.: repertório na qualificação)."""
    encaminhado = bool(est.get("encaminhado_alex")
                       or est.get("status") in ("05", "08"))
    if not encaminhado:
        for o in est.get("oportunidades") or []:
            if o.get("status") in ("encaminhada", "contratada"):
                encaminhado = True
                break
    if not encaminhado:
        return False
    t = _normalizar(texto)
    return any(re.search(p, t) for p in _POS_FECHAMENTO_TEMAS)


def _evento_contratado(est):
    """True quando o evento já foi CONTRATADO (status 08 ou oportunidade
    com status 'contratada'). Diferente de só encaminhado (status 05): a
    contratação é confirmada pelo produtor, nunca pela Renata."""
    if est.get("status") == "08":
        return True
    return any(o.get("status") == "contratada"
               for o in (est.get("oportunidades") or []))


def _motivo_perda_por_texto(texto):
    """Motivo da desistência a partir de evidência textual de preço
    (conservador: só 'preco' quando o texto cita preço/valor/caro; senão
    'outro'). Nunca inventar motivo sem evidência no texto."""
    t = _normalizar(texto)
    if re.search(r"pre[cç]o|valor|caro|dinheiro|or[cç]amento|custa|"
                 r"n[aã]o cabe|fora do (meu )?or[cç]amento", t):
        return "preco"
    return "outro"


def _completar_estado(est):
    """Preenche os campos V2 que faltam num estado legado (JSON antigo)."""
    padroes = {
        "oportunidades": [], "oportunidade_ativa": None, "bloqueado": False,
        "estado_atendimento": "AUTOMATICO", "perguntas_preco": 0,
        "preco_encaminhado": False, "tentativas_tipo": 0,
        "formacao_pendente_validacao": False,
        # RENATA V2 — fronteira com o Alex (11/12/2026) + jornada comercial.
        "reengagements": [], "motivo_perda": None,
        "proposta_enviada_em": None, "indisponivel": False,
        "estado_comercial": "Novo contato",
        "pos_fechamento_redirecionado": False,
        # RENATA V2.1 — estados por campo + anti-loop + localização.
        "endereco": None, "perguntas_repetidas": {},
        "agenda_deferida": False, "local_candidato": None,
        "local_busca_feita": False, "endereco_perguntado": False,
        "referencia_historico": False,
        # RENATA V2.2 — humanização (desvio de preço + som primeiro).
        "desvio_preco_enviado": False, "som_perguntado_primeiro": False,
        # RENATA V2.2.2 — última pergunta feita (campo: "horario",
        # "duracao", "data", ...). Decide como "2h" é interpretado.
        "ultima_pergunta": None, "tempo_ambiguo_vezes": 0,
        "tempo_ambiguo_valor": None, "perfil_tom": None, "variantes": {},
        # RENATA V2.2.3 — integridade comercial: origem por campo, tipo de
        # local (residência × estabelecimento), validação do Maps, log das
        # consultas Places, agenda em 2 momentos, término, público máximo,
        # instrumentos sugeridos (não escolhidos) e som solicitado.
        "campo_origem": {}, "local_tipo": None, "local_texto_original": None,
        "local_validado": False, "log_places": [], "agenda_preliminar": None,
        "agenda_intervalo": None, "termino_dia_seguinte": False,
        "termino_aproximado": False, "publico_maximo": False,
        "instrumentos_sugeridos": [], "som_solicitado": False,
        "em_casa": False,
        # RENATA V2.2.4 — preferência de formação, região do local, data
        # parcial, período, conteúdos já apresentados, geração da busca
        # ao Maps, log do shadow mode do LLM, verificação do resumo.
        "formacao_preferencia": None, "local_regiao": None,
        "local_regiao_validada": False, "data_parcial": None,
        "periodo": None, "conteudos_apresentados": [],
        "local_busca_geracao": 0, "log_llm_shadow": [],
        "resumo_verificacao": [],
        # RENATA V2.2.4 — preferência de formação ("compacta"/"completa",
        # sem presumir integrantes), região/referência do local, data
        # parcial (dia sem mês), período do dia, conteúdos explicativos
        # já apresentados (anti-repetição), geração da busca ao Maps
        # (resposta atrasada nunca sobrescreve busca mais recente), log
        # do shadow mode do LLM e verificação automática do resumo.
        "formacao_preferencia": None, "local_regiao": None,
        "local_regiao_validada": False, "data_parcial": None,
        "periodo": None, "conteudos_apresentados": [],
        "local_busca_geracao": 0, "log_llm_shadow": [],
        "resumo_verificacao": [], "local_rebusca_apos_rejeicao": False,
        # V2.3.4 corretiva: referência geográfica, término informado,
        # conflito de tempo pendente, conexão com a ocasião, pedido
        # explícito de material, buscas Maps já tentadas (limite).
        "ponto_referencia": None, "termino_informado": None,
        "conflito_tempo": None, "conexao_ocasiao_enviada": False,
        "pedido_video_explicito": None, "pedido_mais_videos": False,
        "maps_buscas": [],
        # V2.4 Luna condutora: auditoria das decisões por turno.
        "log_condutora": [],
        # RENATA V2.2.5 — ocasião em texto livre, tipo de espaço,
        # contador de turnos + turno da última pergunta (guarda de
        # pergunta adiada) e flag de esclarecimento único da
        # confirmação de local.
        "ocasiao_informada": None, "categoria_comercial": None,
        "ambiente_tipo": None, "turno": 0, "ultima_pergunta_turno": None,
        "campos_turno": [],
        "local_confirmacao_reperguntada": False,
        # RENATA V2.3 — saudação única persistente, tabela de estados do
        # Maps, registro de handoff ao Alex e falhas seguidas do Luna.
        "saudacao_enviada": False, "maps_estado": "sem_local",
        "handoff": None, "llm_falhas_seguidas": 0,
        "perguntas_combinadas": [], "ultima_pergunta_parceiro": None,
        "formacao_preferencia_solicitada": None,
        "formacao_fora_do_padrao": False,
        "formacao_requer_alinhamento_alex": False,
        "preferencia_economica": False,
        "intencao_contratacao_alta": False, "pergunta_som": False,
        "data_divergente": None,
    }
    for k, v in padroes.items():
        if k not in est:
            est[k] = v
    # campo_estado: estados antigos ganham o dict com o padrão conforme o
    # campo já esteja preenchido (CONFIRMADO) ou não (NAO_INFORMADO).
    ce = est.get("campo_estado")
    if not isinstance(ce, dict):
        ce = {}
        est["campo_estado"] = ce
    for campo in CAMPOS_ESTADO:
        if campo not in ce:
            ce[campo] = ("CONFIRMADO" if est.get(campo) not in (None, [], "")
                         else "NAO_INFORMADO")
    if not isinstance(est.get("perguntas_repetidas"), dict):
        est["perguntas_repetidas"] = {}
    return est
def _tem_info_util(info, est=None):
    """True quando a mensagem (ou o estado já acumulado) traz informação
    útil para a qualificação: data, tipo de evento, pergunta de preço,
    horário, local, público, estilos, formação etc.

    Correção 11/12/2026 (bug do print 01:14/01:25/01:31): sem isto, um
    cliente que já tinha dado a data e perguntado o preço ficava preso na
    etapa 2 — processar() retornava aguardar_cliente com mensagens=[] —
    e, após um reinício do Render (estado perdido), recebia a saudação
    de novo. Com informação útil, a etapa 2 é pulada: ja_conhece fica
    como não informado e o fluxo segue para a etapa 3."""
    chaves = ("data", "data_indefinida", "tipo_evento", "pergunta_preco",
              "horario", "local", "cidade", "bairro", "endereco", "publico",
              "estilos", "integrantes", "som_no_local", "ambiente",
              "duracao", "nome", "referencia_historico", "tempo_ambiguo",
              # RENATA V2.2.2 — tipo ambíguo ("confraternização da nossa
              # empresa") TAMBÉM é informação útil: o cliente já deu a
              # ocasião parcial — a saudação vai junto com a próxima
              # pergunta (a data) no mesmo turno, e a ocasião é
              # esclarecida na etapa 8 (MSG_TIPO).
              "tipo_ambiguo", "intencao_show", "pergunta_som",
              "formacao_preferencia_solicitada", "preferencia_economica",
              "intencao_contratacao_alta")
    if any(info.get(c) for c in chaves):
        return True
    if est:
        acumuladas = ("data", "tipo_evento", "cidade", "local", "horario",
                      "duracao", "publico", "estilos", "integrantes")
        if any(est.get(c) for c in acumuladas):
            return True
    return False


def novo_estado(contato):
    return {
        "contato": contato, "nome": None, "genero": None, "origem": None,
        "status": "01",
        "etapa": 1, "ja_conhece": None, "data": None, "data_indefinida": False,
        "situacao_agenda": None, "conflito": None, "cidade": None,
        "bairro": None, "local": None, "endereco": None, "horario": None,
        "duracao": None,
        "termino": None, "tipo_evento": None, "som_no_local": None,
        "ambiente": None, "publico": None, "estilos": [], "integrantes": None,
        "instrumentos_adicionais": [], "videos_enviados": [],
        "avaliacao_som": None, "som_mensagem_enviada": False,
        "pendencias": [], "observacoes": None,
        "humano_ativo": False, "processados": [], "historico": [],
        "followup_estagio": 0, "ultima_atividade": None,
        "followup_suspenso": False, "ficha": None, "ficha_chat": None,
        "encaminhado_alex": False,
        # RENATA V2.1 — estados por campo (NAO_INFORMADO no início),
        # anti-loop (contador de perguntas por campo), agenda deferida
        # (consulta só após tipo+data+cidade/bairro+horário/duração),
        # confirmação de local (lugares.py) e referência ao histórico.
        "campo_estado": {c: "NAO_INFORMADO" for c in CAMPOS_ESTADO},
        "perguntas_repetidas": {}, "agenda_deferida": False,
        "local_candidato": None, "local_busca_feita": False,
        "endereco_perguntado": False, "referencia_historico": False,
        # RENATA V2.2 — humanização: desvio de preço (1ª pergunta de
        # preço → pergunta quente de qualificação, uma só vez) e som
        # primeiro (1ª mensagem com tipo conhecido → pergunta sobre a
        # estrutura de som antes da data).
        "desvio_preco_enviado": False, "som_perguntado_primeiro": False,
        # RENATA V2.2.2 — última pergunta feita pela Renata (campo) +
        # contador de ambiguidades de tempo seguidas + valor ambíguo
        # guardado (para resolver quando o cliente responder "horário"
        # ou "duração") + perfil de tom + rotação de variantes.
        "ultima_pergunta": None, "tempo_ambiguo_vezes": 0,
        "tempo_ambiguo_valor": None, "perfil_tom": None, "variantes": {},
        # RENATA V2.2.3 — integridade comercial: origem por campo, tipo de
        # local (residência × estabelecimento), validação do Maps, log das
        # consultas Places, agenda em 2 momentos, término, público máximo,
        # instrumentos sugeridos (não escolhidos) e som solicitado.
        "campo_origem": {}, "local_tipo": None, "local_texto_original": None,
        "local_validado": False, "log_places": [], "agenda_preliminar": None,
        "agenda_intervalo": None, "termino_dia_seguinte": False,
        "termino_aproximado": False, "publico_maximo": False,
        "instrumentos_sugeridos": [], "som_solicitado": False,
        "em_casa": False,
        # RENATA V2.2.4 — preferência de formação, região do local, data
        # parcial, período, conteúdos já apresentados, geração da busca
        # ao Maps, log do shadow mode do LLM, verificação do resumo.
        "formacao_preferencia": None, "local_regiao": None,
        "local_regiao_validada": False, "data_parcial": None,
        "periodo": None, "conteudos_apresentados": [],
        "local_busca_geracao": 0, "log_llm_shadow": [],
        "resumo_verificacao": [], "local_rebusca_apos_rejeicao": False,
        # V2.3.4 corretiva: referência geográfica, término informado,
        # conflito de tempo pendente, conexão com a ocasião, pedido
        # explícito de material, buscas Maps já tentadas (limite).
        "ponto_referencia": None, "termino_informado": None,
        "conflito_tempo": None, "conexao_ocasiao_enviada": False,
        "pedido_video_explicito": None, "pedido_mais_videos": False,
        "maps_buscas": [],
        # V2.4 Luna condutora: auditoria das decisões por turno.
        "log_condutora": [],
        # RENATA V2.2.5 — ocasião em texto livre (ocasiao_informada +
        # categoria_comercial), tipo de espaço (ambiente_tipo), contador
        # de turnos + turno da última pergunta (guarda de pergunta
        # adiada, Bug 6) e flag de esclarecimento único da confirmação
        # de local (Bug 1/2).
        "ocasiao_informada": None, "categoria_comercial": None,
        "ambiente_tipo": None, "turno": 0, "ultima_pergunta_turno": None,
        "campos_turno": [],
        "local_confirmacao_reperguntada": False,
        # RENATA V2.3 — saudação única, estados do Maps, handoff, Luna.
        "saudacao_enviada": False, "maps_estado": "sem_local",
        "handoff": None, "llm_falhas_seguidas": 0,
        "perguntas_combinadas": [], "ultima_pergunta_parceiro": None,
        "formacao_preferencia_solicitada": None,
        "formacao_fora_do_padrao": False,
        "formacao_requer_alinhamento_alex": False,
        "preferencia_economica": False,
        "intencao_contratacao_alta": False, "pergunta_som": False,
        "data_divergente": None,
        # RENATA V2 — estados persistentes, memória por evento e intenção.
        "estado_atendimento": "AUTOMATICO", "bloqueado": False,
        "bloqueio_motivo": None, "oportunidades": [],
        "oportunidade_ativa": None, "perguntas_preco": 0,
        "preco_encaminhado": False, "tentativas_tipo": 0,
        "formacao_pendente_validacao": False,
        # RENATA V2 — fronteira com o Alex (11/12/2026) + jornada comercial.
        # reengagements: auditoria [{em, motivo}]. motivo_perda: None /
        # "preco" / "outro". proposta_enviada_em: ISO, gravado quando a
        # ficha é encaminhada. indisponivel: marcado pelo produtor.
        # estado_comercial: um dos 13 estados (ver ESTADOS_COMERCIAIS).
        # pos_fechamento_redirecionado: o redirecionamento de pós-fechamento
        # é enviado uma só vez por contato; depois, só silêncio.
        "reengagements": [], "motivo_perda": None,
        "proposta_enviada_em": None, "indisponivel": False,
        "estado_comercial": "Novo contato",
        "pos_fechamento_redirecionado": False,
    }


# V2.2.5 — ordem das perguntas na conversa (guarda de pergunta adiada,
# Bug 6): o tipo vem primeiro (desvio de preço), depois data, local,
# cidade/bairro, horário, duração, som, ambiente, público, estilos e
# formação. Um campo só "avança" em relação ao perguntado quando vem
# DEPOIS dele nesta ordem.
_CAMPO_ORDEM = {"tipo_evento": 0, "ocasiao_informada": 0,
                "categoria_comercial": 0, "data": 1, "local": 2,
                "local_regiao": 2, "cidade": 3, "bairro": 3,
                "cidade_bairro": 3, "horario": 4, "duracao": 5,
                "som_no_local": 6, "ambiente": 7, "ambiente_tipo": 7,
                "publico": 8, "estilos": 9, "integrantes": 10,
                "formacao_preferencia": 10}


class Renata:
    """Simulador do atendimento. `agenda` é um dict data->lista de eventos
    (injeção para testes) ou None (usa a integração real com o Google Agenda
    quando a data é informada). `ativacao_em` é a marca d'água de ativação:
    mensagens recebidas antes dela são ignoradas (proteção das conversas
    existentes — a automação só atende mensagens novas e retoma atendimentos
    que ela mesma iniciou)."""

    def __init__(self, diretorio_estado=None, agenda=None, agenda_ok=True,
                 ativacao_em=None, reengagement_dias_sem_contato=None,
                 llm=None):
        self.contatos = {}
        # RENATA V2.2.3 — trava de concorrência: processar() pode ser
        # chamado por várias threads (webhook) ao mesmo tempo; sem a trava,
        # salvar() quebra com "dictionary changed size during iteration"
        # quando outro contato é criado no meio da iteração (bug real,
        # reproduzido no teste Z04). A trava serializa o processamento:
        # as mensagens de um mesmo cliente ficam ordenadas e o estado é
        # atualizado atomicamente.
        self._lock = threading.Lock()
        self.diretorio_estado = diretorio_estado
        self.agenda = agenda  # dict {"DD/MM/AAAA": [eventos]} ou None
        self.agenda_ok = agenda_ok
        # RENATA V2.2.3 — provedor do modelo de linguagem (objeto com
        # .completar(system, user), ex.: renata_llm.FakeProvider nos testes).
        # None = usa o provedor OpenAI-compatível quando habilitado por
        # variável de ambiente (RENATA_LLM_ENABLED=true + RENATA_LLM_API_KEY).
        self.llm = llm
        self.llm_config = config_llm() if _LLM_DISPONIVEL else None
        # RENATA V2.3 — contadores de chamadas ao Luna (expostos no
        # /health): total tentado, ok (novos/sem novos dados), vazia e
        # falha (comunicação/timeout/validação/armazenamento/sem chave).
        self.llm_contadores = {"total": 0, "ok": 0, "vazia": 0,
                               "falha": 0}
        # V2.4 — métricas da Luna condutora (relatório/auditoria/health).
        self.condutora_metricas = (MetricasCondutora()
                                   if _CONDUTORA_DISPONIVEL else None)
        self.ativacao_em = ativacao_em
        # RENATA V2 — fronteira com o Alex: prazo mínimo sem contato para o
        # reengagement por tempo. Padrão None = NÃO DEFINIDO (o marketing não
        # fixou número; reengagement por tempo DESABILITADO até o Adilson
        # definir). Passar um número habilita a condição por tempo.
        self.reengagement_dias_sem_contato = (
            REENGAGEMENT_DIAS_SEM_CONTATO
            if reengagement_dias_sem_contato is None
            else reengagement_dias_sem_contato)
        # RENATA V2 — persistência SQLite (renata_store.py). Quando
        # diretorio_estado é informado, o estado vive em
        # <diretorio_estado>/renata.db; JSONs legados são migrados uma vez
        # (idempotente) se o SQLite estiver vazio. Sem diretorio_estado
        # (testes em memória), o comportamento é só memória, como antes.
        self.store = None
        self.db_path = None  # RENATA V2.2: caminho efetivo do SQLite
        if diretorio_estado:
            try:
                from renata_store import RenataStore
            except ImportError:  # importado de outro diretório
                import sys as _sys
                _sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                from renata_store import RenataStore
            os.makedirs(diretorio_estado, exist_ok=True)
            # RENATA V2.2 (persistência real, 11/12/2026): o caminho do
            # SQLite pode ser sobrescrito por RENATA_DB_PATH. Sem a
            # variável, o padrão continua <diretorio_estado>/renata.db.
            # No Render, o disco persistente é montado em /data e a
            # variável deve apontar para /data/renata.db — sem isso, o
            # banco vive no disco efêmero e é apagado a cada reinício,
            # sono ou deploy (plano gratuito). A variável é lida AQUI
            # (e não só em RenataStore) porque o Renata sempre passava
            # um db_path explícito, o que tornava o RENATA_DB_PATH do
            # store inalcançável em produção. Sem disco persistente, a
            # memória (inclusive HUMANO_ATIVO) se perde no reinício — a
            # Renata pode voltar a interferir numa negociação do Alex.
            db_path = os.environ.get("RENATA_DB_PATH") or os.path.join(
                diretorio_estado, "renata.db")
            self.store = RenataStore(db_path=db_path)
            # Caminho efetivo do banco (exposto em /health como
            # db_persistente — ver api/webhook.py::saude).
            self.db_path = self.store.db_path
            if not self.store.list_contacts():
                self.store.migrate_from_json(diretorio_estado)
            for contato in self.store.list_contacts():
                est = self.store.load_contact(contato)
                if est:
                    self.contatos[contato] = _completar_estado(est)
            self._sincronizar_oportunidades_v233()
            # Marca d'água: SQLite primeiro; parâmetro depois; arquivo
            # .ativacao como fallback (compat com o webhook).
            iso = self.store.get_ativacao()
            if iso:
                try:
                    self.ativacao_em = datetime.fromisoformat(iso)
                except ValueError:
                    pass
            elif ativacao_em is not None:
                self.ativacao_em = ativacao_em
                try:
                    self.store.set_ativacao(ativacao_em.isoformat())
                except Exception:
                    pass
            else:
                caminho = os.path.join(diretorio_estado, ".ativacao")
                if os.path.isfile(caminho):
                    try:
                        with open(caminho, encoding="utf-8") as fh:
                            ts = fh.read().strip()
                        if ts:
                            self.ativacao_em = datetime.fromisoformat(ts)
                            self.store.set_ativacao(ts)
                    except (OSError, ValueError):
                        pass
        # Sem diretorio_estado, o estado é só memória (testes): sem store,
        # sem migração, sem arquivos.

    def marcar_ativacao(self, momento=None):
        """Define a marca d'água de ativação. A partir daqui, mensagens novas
        são atendidas; mensagens anteriores (ex.: as 36 não lidas existentes
        no vínculo) são ignoradas até o contato escrever de novo."""
        self.ativacao_em = momento or datetime.now()
        # RENATA V2 — grava no SQLite e mantém o arquivo .ativacao como
        # fallback, para a marca sobreviver a reinício.
        if self.store is not None:
            try:
                self.store.set_ativacao(self.ativacao_em.isoformat())
            except Exception:
                pass
        if self.diretorio_estado:
            try:
                os.makedirs(self.diretorio_estado, exist_ok=True)
                with open(os.path.join(self.diretorio_estado, ".ativacao"),
                          "w", encoding="utf-8") as fh:
                    fh.write(self.ativacao_em.isoformat())
            except OSError:
                pass
        return self.ativacao_em

    # -- persistência ------------------------------------------------------
    def _sincronizar_estado_atendimento(self, est):
        """Calcula o estado de atendimento V2 a partir dos campos, grava no
        estado e no store (via set_estado_atendimento). Chamado por salvar()."""
        estado = _calcular_estado_atendimento(est)
        est["estado_atendimento"] = estado
        if self.store is not None:
            try:
                self.store.set_estado_atendimento(est["contato"], estado)
            except Exception:
                pass
        return estado

    def _sincronizar_estado_comercial(self, est, agora=None):
        """Calcula o estado comercial V2 (13 estados, marketing 11/12/2026)
        e grava no estado (ele já vai dentro do dict salvo no store — nada
        extra a fazer no store). Chamado por salvar()."""
        estado = _calcular_estado_comercial(est, agora)
        est["estado_comercial"] = estado
        return estado

    def estado_comercial(self, contato, agora=None):
        """Consulta o estado comercial V2 do contato (um dos 13 estados).
        Com `agora`, recalcula nessa referência (útil para 'Aguardando
        decisão' e 'Pós-venda', que dependem do tempo); sem ela, devolve o
        valor sincronizado no último salvar()."""
        est = self._estado(contato)
        if agora is not None:
            return _calcular_estado_comercial(est, agora)
        if not est.get("estado_comercial"):
            return _calcular_estado_comercial(est)
        return est["estado_comercial"]

    def marcar_indisponivel(self, contato, motivo=None):
        """Marca o contato como indisponibilidade de agenda (decisão do
        produtor — a Renata nunca declara indisponibilidade sozinha).
        O estado comercial passa a 'Indisponibilidade de agenda'."""
        est = self._estado(contato)
        est["indisponivel"] = True
        pend = "indisponibilidade de agenda"
        if motivo:
            pend += " — %s" % motivo
        est["pendencias"] = list(dict.fromkeys(
            (est.get("pendencias") or []) + [pend]))
        self.salvar()
        return est

    def salvar(self):
        # Sincroniza o estado de atendimento de todos os contatos antes de
        # persistir (vale também em memória: o campo fica atualizado).
        # V2.2.3 — itera sobre uma cópia: outra thread pode criar um
        # contato no meio da iteração (defesa em profundidade; a trava de
        # processar() já serializa, mas salvar() também é chamado direto).
        agora = datetime.now()
        for est in list(self.contatos.values()):
            self._sincronizar_estado_atendimento(est)
            self._sincronizar_estado_comercial(est, agora)
        if self.store is not None:
            for contato, est in list(self.contatos.items()):
                self.store.save_contact(contato, est)
            return
        if not self.diretorio_estado:
            return
        os.makedirs(self.diretorio_estado, exist_ok=True)
        for contato, est in self.contatos.items():
            seguro = re.sub(r"\W+", "_", contato)
            with open(os.path.join(self.diretorio_estado, seguro + ".json"),
                      "w", encoding="utf-8") as fh:
                json.dump(est, fh, ensure_ascii=False, indent=2)

    def _estado(self, contato):
        if contato not in self.contatos:
            self.contatos[contato] = novo_estado(contato)
        return _completar_estado(self.contatos[contato])

    # -- V2.3.3: contato × oportunidades × pendências --------------------
    def _sincronizar_oportunidades_v233(self):
        """Migração V2.3.3 (idempotente): espelha codigo/responsavel do
        store nas oportunidades em memória e garante que contato
        encaminhado/humano tenha uma oportunidade identificável
        (DF-###) com responsavel='alex'. NUNCA desbloqueia ninguém:
        humano_ativo/encaminhado_alex não são tocados."""
        if self.store is None:
            return
        for contato, est in list(self.contatos.items()):
            try:
                do_store = {o["id"]: o for o in
                            self.store.list_oportunidades(contato)}
            except Exception:
                continue
            for opp in est.get("oportunidades") or []:
                reg = do_store.get(opp.get("id"))
                if reg:
                    opp["codigo"] = reg.get("codigo")
                    opp["responsavel"] = reg.get("responsavel") or "renata"
            bloqueado = bool(est.get("humano_ativo")
                             or est.get("encaminhado_alex"))
            if bloqueado and not (est.get("oportunidades")):
                opp = self._criar_oportunidade(est, self._campos_evento(est))
                opp["responsavel"] = "alex"
                opp["status"] = ("humano_ativo" if est.get("humano_ativo")
                                 else "aguardando_produtor")
                try:
                    self.store.save_oportunidade(
                        contato, self._campos_evento(est),
                        oportunidade_id=opp["id"], status=opp["status"],
                        codigo=opp.get("codigo"), responsavel="alex")
                except Exception:
                    pass
            elif bloqueado:
                ativa = self._oportunidade_ativa(est)
                if ativa is not None and ativa.get("responsavel") != "alex":
                    ativa["responsavel"] = "alex"
                    try:
                        self.store.atualizar_oportunidade(
                            ativa.get("codigo"), responsavel="alex")
                    except Exception:
                        pass
        self.salvar()

    def _proximo_codigo_memoria(self):
        maior = 100
        for est in self.contatos.values():
            for opp in est.get("oportunidades") or []:
                m = re.fullmatch(r"DF-(\d+)", str(opp.get("codigo") or ""))
                if m:
                    maior = max(maior, int(m.group(1)))
        return "DF-%d" % (maior + 1)

    def controle_humano_ativo(self, contato):
        """True se o humano está no controle deste contato (checagem
        imediatamente antes de qualquer envio — janela do eco)."""
        est = self.contatos.get(contato)
        if est is not None and est.get("humano_ativo"):
            return True
        if self.store is not None:
            try:
                return self.store.get_estado_atendimento(
                    contato) == "HUMANO_ATIVO"
            except Exception:
                # V2.4 B8 falha segura: controle humano duvidoso /
                # estado inacessível = SILÊNCIO (nunca arriscar
                # interferir numa negociação do Alex).
                return True
        return False

    def criar_pendencia(self, contato, tipo, descricao=None):
        """Cria pendência persistente (fila V2.3.3) vinculada ao contato
        e à oportunidade ativa. Retorna o id ou None (sem store)."""
        est = self._estado(contato)
        ativa = self._oportunidade_ativa(est)
        codigo = ativa.get("codigo") if ativa else None
        if self.store is None:
            return None
        try:
            return self.store.criar_pendencia(
                contato, tipo, descricao, oportunidade_codigo=codigo)
        except Exception:
            return None

    def _auditar(self, ator, acao, contato=None, codigo=None,
                 detalhe=None):
        if self.store is not None:
            try:
                self.store.registrar_auditoria(
                    ator, acao, contato=contato,
                    oportunidade_codigo=codigo, detalhe=detalhe)
            except Exception:
                pass

    # -- memória por evento (RENATA V2) ------------------------------------
    def _oportunidade_ativa(self, est):
        for o in est.get("oportunidades") or []:
            if o.get("id") == est.get("oportunidade_ativa"):
                return o
        return None

    def _campos_evento(self, est):
        dados = {}
        for k in EVENT_FIELDS:
            v = est.get(k)
            dados[k] = list(v) if isinstance(v, list) else v
        return dados

    def _criar_oportunidade(self, est, dados):
        """Cria uma oportunidade (SQLite + lista em memória) e a torna ativa.
        V2.3.3: toda oportunidade nasce com codigo DF-### e responsavel."""
        responsavel = "alex" if est.get("humano_ativo") else "renata"
        if self.store is not None:
            codigo = self.store.proximo_codigo()
            nid = self.store.save_oportunidade(
                est["contato"], dados, status="aberta", codigo=codigo,
                responsavel=responsavel)
        else:
            nid = max([o.get("id", 0) for o in est.get("oportunidades") or []],
                      default=0) + 1
            codigo = self._proximo_codigo_memoria()
        opp = {"id": nid, "status": "aberta", "codigo": codigo,
               "responsavel": responsavel}
        opp.update(dados)
        est.setdefault("oportunidades", []).append(opp)
        est["oportunidade_ativa"] = nid
        return opp

    def _atualizar_oportunidade_ativa(self, est, status=None):
        """Espelha os campos do evento do estado na oportunidade ativa
        (cria a primeira oportunidade quando ainda não existe)."""
        dados = self._campos_evento(est)
        if not any(dados.get(k) for k in
                   ("data", "tipo_evento", "cidade", "local", "horario")):
            return None
        opp = self._oportunidade_ativa(est)
        if opp is None:
            opp = self._criar_oportunidade(est, dados)
            if status:
                opp["status"] = status
                if self.store is not None:
                    try:
                        self.store.save_oportunidade(
                            est["contato"], dados, oportunidade_id=opp["id"],
                            status=status)
                    except Exception:
                        pass
            return opp
        opp.update(dados)
        if status:
            opp["status"] = status
        if self.store is not None:
            try:
                self.store.save_oportunidade(
                    est["contato"], dados, oportunidade_id=opp["id"],
                    status=opp.get("status", "aberta"))
            except Exception:
                pass
        return opp

    def _pode_reengajar(self, est, info, agora, texto=None,
                        ultima_anterior=None):
        """Fronteira com o Alex (decisão do Adilson, 11/12/2026 ~02:12): a
        Renata só volta a responder num chat já encaminhado ao Alex quando
        TODAS as condições abaixo valem — a decisão olha o HISTÓRICO e a
        oportunidade anterior (status, data do evento, encaminhamento), não
        só o texto da última mensagem (correção do marketing, 11/12/2026
        ~02:13). Mensagens sobre a negociação em andamento ou de
        pós-fechamento NUNCA disparam reengagement, mesmo que mencionem um
        evento.
        (a) NOVO EVENTO: a mensagem traz data diferente da oportunidade
            ativa/encaminhada, ou intenção explícita de nova contratação
            ('novamente', 'de novo', 'outro aniversário', 'novo evento'...).
        (b) TEMPO SUFICIENTE: a data do evento anterior já passou, OU os
            dias desde a última atividade >= reengagement_dias_sem_contato
            — esta segunda condição só vale quando o parâmetro está definido
            (não-None); com o padrão None ela fica DESABILITADA até o
            Adilson definir o prazo.
        `ultima_anterior` é a última atividade ANTES desta mensagem (em
        processar() ela já foi sobrescrita pela mensagem atual)."""
        if est.get("sessao_encerrada"):
            # V2.3.3 (Astra): sessão encerrada por comando não reabre
            # sozinha — nem para "novo evento" (isso é V2.3.6).
            return False
        if not (est.get("encaminhado_alex") or est.get("humano_ativo")
                or est.get("status") == "08"):
            return False
        texto = texto or ""
        if _eh_pos_fechamento(texto, est):
            return False
        opp = self._oportunidade_ativa(est)
        prev = (opp.get("data") if opp and opp.get("data")
                else est.get("data"))
        if not prev:
            return False
        t = _normalizar(texto)
        novo_evento = bool(info.get("data") and info["data"] != prev)
        if not novo_evento:
            frases_nova_contratacao = (
                "novamente", "de novo", "outro aniversário",
                "outro aniversario", "outra festa", "outro evento",
                "novo evento", "contratar novamente", "outro show",
                "outra data", "outro casamento")
            novo_evento = any(f in t for f in frases_nova_contratacao)
        if not novo_evento:
            return False
        try:
            data_prev = datetime.strptime(prev, "%d/%m/%Y").date()
            if data_prev < agora.date():
                return True
        except (ValueError, TypeError):
            pass
        param = self.reengagement_dias_sem_contato
        if param is not None:
            ultima = ultima_anterior if ultima_anterior is not None \
                else est.get("ultima_atividade")
            if ultima:
                try:
                    dias = (agora - datetime.fromisoformat(ultima)
                            ).total_seconds() / 86400
                    if dias >= param:
                        return True
                except ValueError:
                    pass
        return False

    def _iniciar_reengagement(self, est, info, agora):
        """Abre um NOVO ciclo de contratação após encaminhamento: cria uma
        nova oportunidade (a anterior fica intacta), reseta
        encaminhado_alex/humano_ativo, limpa os marcadores do ciclo anterior
        (proposta, motivo de perda, indisponibilidade) e registra a
        auditoria em est['reengagements']. A saudação NÃO se repete: a
        etapa vai para 3 (o contato já conhece a Renata — usa o histórico)."""
        opp = self._oportunidade_ativa(est)
        prev = (opp.get("data") if opp and opp.get("data")
                else est.get("data"))
        nova_data = info.get("data") or "sem data informada"
        try:
            passou = (datetime.strptime(prev, "%d/%m/%Y").date()
                      < agora.date()) if prev else False
        except (ValueError, TypeError):
            passou = False
        if passou:
            motivo = ("novo evento em %s; evento anterior (%s) já passou"
                      % (nova_data, prev))
        else:
            motivo = ("novo evento em %s após encaminhamento"
                      % nova_data)
        self._criar_nova_oportunidade(est, info)
        est["encaminhado_alex"] = False
        est["humano_ativo"] = False
        est["status"] = "02"
        est["proposta_enviada_em"] = None
        est["motivo_perda"] = None
        est["indisponivel"] = False
        est["followup_suspenso"] = False
        # RENATA V2.1 — novo ciclo: a intenção de orçamento do ciclo anterior
        # não reordena a consulta de agenda do novo evento.
        est["perguntas_preco"] = 0
        est["preco_encaminhado"] = False
        est["tentativas_tipo"] = 0
        est["agenda_deferida"] = False
        est.setdefault("reengagements", []).append(
            {"em": agora.isoformat(), "motivo": motivo})
        est["observacoes"] = ((est.get("observacoes") or "") +
            " Reengagement: novo evento após encaminhamento.").strip()
        return est

    def _detectar_novo_evento(self, est, info):
        """True quando a mensagem traz data E tipo claramente diferentes dos
        da oportunidade ativa (ex.: aniversário 20/12 → casamento 15/01):
        é outro evento, não uma correção do mesmo."""
        if not est.get("oportunidades"):
            return False
        if not (est.get("data") and est.get("tipo_evento")):
            return False
        nd, nt = info.get("data"), info.get("tipo_evento")
        return bool(nd and nt and nd != est["data"]
                    and nt != est["tipo_evento"])

    def _criar_nova_oportunidade(self, est, info):
        """Abre uma nova oportunidade para o novo evento e zera os campos do
        evento no estado (a anterior é preservada intacta)."""
        dados = {k: info.get(k) for k in EVENT_FIELDS
                 if info.get(k) is not None}
        for k in EVENT_FIELDS:
            est[k] = [] if k in ("estilos", "instrumentos_adicionais") else None
        est["data_indefinida"] = False
        est["avaliacao_som"] = None
        est["som_mensagem_enviada"] = False
        est["videos_enviados"] = []
        est["etapa"] = 3
        # RENATA V2.1 — novo evento: zera os estados por campo do evento
        # anterior (o nome do cliente é preservado) e o anti-loop.
        for campo in CAMPOS_ESTADO:
            if campo != "nome":
                _set_campo_estado(est, campo, "NAO_INFORMADO")
        est["perguntas_repetidas"] = {}
        est["agenda_deferida"] = False
        est["local_candidato"] = None
        est["local_busca_feita"] = False
        est["endereco_perguntado"] = False
        est["referencia_historico"] = False
        opp = self._criar_oportunidade(est, dados)
        est["observacoes"] = ((est.get("observacoes") or "") +
            " Novo evento identificado (tipo/data diferentes) — nova "
            "oportunidade criada; anterior preservada.").strip()
        return opp

    # -- consulta de agenda -------------------------------------------------
    def _consultar(self, data, horario=None, duracao_horas=None,
                   momento=None, est=None):
        """Consulta de disponibilidade V2.1: usa o módulo agenda.py quando
        disponível (avaliar_disponibilidade); senão, o comportamento atual
        (agenda injetada nos testes ou consultar_agenda_google) como
        fallback. Em nenhum caso emite MSG_DISP_SEM_AGENDA.
        V2.2.3 — agenda em 2 momentos: o resultado é registrado como
        preliminar (na data) ou de intervalo (com horário+duração) no estado,
        com os parâmetros usados; `situacao_agenda` continua sendo o mais
        recente (compatibilidade da ficha)."""
        if self.agenda is not None:
            eventos = self.agenda.get(data, [])
            resultado = consultar_disponibilidade(
                data, eventos, self.agenda_ok, horario=horario,
                duracao_horas=duracao_horas,
                genero=(est or {}).get("genero"))
        else:
            try:
                import agenda as _agenda_mod
                eventos, ok = _agenda_mod.consultar_agenda_google(data)
                # V2.3.3+ — gênero p/ vocativo, só se o módulo aceita
                # (mock/módulo antigo sem o parâmetro continua válido).
                import inspect as _inspect
                _kwargs_agenda = {"horario": horario,
                                  "duracao_horas": duracao_horas}
                if "genero" in _inspect.signature(
                        _agenda_mod.avaliar_disponibilidade).parameters:
                    _kwargs_agenda["genero"] = (est or {}).get("genero")
                res = _agenda_mod.avaliar_disponibilidade(
                    data, eventos, ok, **_kwargs_agenda)
                resultado = {"situacao": res.get("situacao"),
                             "mensagem": res.get("mensagem"),
                             "eventos": res.get("eventos") or [],
                             "conflito": res.get("conflito")}
            except Exception:
                eventos, ok = consultar_agenda_google(data)
                resultado = consultar_disponibilidade(
                    data, eventos, ok, horario=horario,
                    duracao_horas=duracao_horas,
                    genero=(est or {}).get("genero"))
        if est is not None and momento in ("preliminar", "intervalo"):
            registro = {"situacao": resultado.get("situacao"),
                        "data": data, "horario": horario,
                        "duracao_horas": duracao_horas,
                        "eventos": resultado.get("eventos") or [],
                        "conflito": resultado.get("conflito")}
            if momento == "preliminar":
                est["agenda_preliminar"] = registro
            else:
                est["agenda_intervalo"] = registro
        return resultado

    def _reconsultar_intervalo(self, est):
        """Momento 2 da Agenda: quando horário e duração já estão definidos e
        o resultado de intervalo está ausente ou desatualizado, re-consulta
        com os parâmetros atuais. Retorna o resultado ou None."""
        data = est.get("data")
        horario = est.get("horario")
        duracao = est.get("duracao")
        if not data or not horario or not duracao:
            return None
        # A consulta deferida (agenda_deferida) é da etapa 9: ela entrega a
        # mensagem ao cliente no momento certo — não antecipar aqui.
        if est.get("agenda_deferida"):
            return None
        duracao_horas = _duracao_horas(duracao)
        if duracao_horas is None:
            return None
        atual = est.get("agenda_intervalo") or {}
        if (atual.get("data") == data
                and atual.get("horario") == horario
                and atual.get("duracao_horas") == duracao_horas):
            return None
        return self._consultar(data, horario=horario,
                               duracao_horas=duracao_horas,
                               momento="intervalo", est=est)

    def _aplicar_resultado_agenda(self, est, msgs, resultado, silencioso=False):
        """Registra o resultado da consulta no estado, anexa a mensagem (se
        houver) e registra a pendência quando há conflito ou quando a agenda
        está indisponível (PENDENTE_PRODUCAO — sem prometer verificação).
        V2.2.3 — vocabulário alinhado ao agenda.py: HORARIO_OCUPADO gera
        pendência própria (antes caía no `else` e não gerava nada);
        POSSIVEL_CONFLITO_LOGISTICO/DADOS_INSUFICIENTES pedem avaliação da
        produção; AGENDA_INDISPONIVEL no momento 2 não apaga o momento 1.
        silencioso=True: registra o resultado sem mandar mensagem ao cliente
        (momento 2 — a decisão final é do Alex)."""
        est["situacao_agenda"] = resultado["situacao"]
        est["conflito"] = resultado.get("conflito")
        if resultado.get("mensagem") and not silencioso:
            msgs.append(resultado["mensagem"])
        situacao = resultado["situacao"]
        if situacao == "conflito":
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["conflito de data — decisão do Adilson"]))
        elif situacao == "HORARIO_OCUPADO":
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["horário ocupado — decisão da produção"]))
        elif situacao in ("POSSIVEL_CONFLITO_LOGISTICO",
                          "DADOS_INSUFICIENTES"):
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["disponibilidade pendente — confirmar com a produção"]))
        elif situacao in ("PENDENTE_PRODUCAO", "AGENDA_INDISPONIVEL"):
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["disponibilidade pendente — confirmar com a produção"]))
            est["pendencias"] = [
                p for p in est["pendencias"] if "conflito de data" not in p]
        else:
            # Data livre (ou sem conflito): as pendências antigas de
            # disponibilidade não valem mais (V2.2.3 — invalidação: o
            # intervalo foi re-consultado e está livre, então "conflito de
            # data", "horário ocupado" e "disponibilidade pendente" somem).
            est["pendencias"] = [
                p for p in (est.get("pendencias") or [])
                if "conflito de data" not in p
                and "horário ocupado" not in p
                and "disponibilidade pendente" not in p]

    def _deve_deferir_agenda(self, est, info):
        """True quando a mensagem ATUAL traz intenção de orçamento E ainda
        falta algum pré-requisito da consulta (tipo, cidade/bairro, horário,
        duração). Nesse caso a Renata prioriza o tipo de evento e só consulta
        a agenda depois do máximo coletado (fluxo em 13 passos do marketing).
        A intenção é a da mensagem atual: um "quanto custa?" de turnos
        anteriores não reordena a consulta que já está em curso."""
        if not info.get("pergunta_preco"):
            return False
        if est.get("situacao_agenda") is not None:
            return False
        return (not est.get("tipo_evento")
                or _falta_localizacao(est)
                or _campo_pendente(est, "horario")
                or _campo_pendente(est, "duracao"))

    def _etapa_apos_tipo(self, est):
        """Após o tipo: com agenda deferida e campos de localização/horário/
        duração ainda pendentes, volta para a etapa 5 (o fluxo natural
        5→6→7→8→9 completa o resto e a consulta acontece na entrada da 9);
        senão, segue para a etapa 9."""
        if est.get("agenda_deferida") and (
                _falta_localizacao(est)
                or _campo_pendente(est, "horario")
                or _campo_pendente(est, "duracao")):
            return 5
        return 9

    def _tem_pergunta_pendente_a_frente(self, est):
        """True quando ainda há perguntas a fazer depois da localização
        (o endereço completo só é perguntado quando há mais o que perguntar
        — nunca como trava do encaminhamento)."""
        if _campo_pendente(est, "horario"):
            return True
        if _campo_pendente(est, "duracao"):
            return True
        if _campo_pendente(est, "tipo_evento"):
            return True
        if _campo_pendente(est, "estilos"):
            return True
        if _campo_pendente(est, "integrantes"):
            return True
        return False

    # -- anti-loop global (RENATA V2.1) -------------------------------------
    def _marcar_pendente_humano(self, est, campo):
        """Marca o campo como PENDENTE_HUMANO e registra a pendência na ficha
        (o Alex/produção resolve; o atendimento NÃO trava)."""
        _set_campo_estado(est, campo, "PENDENTE_HUMANO")
        rotulo = ROTULOS_CAMPO.get(campo, campo)
        est["pendencias"] = list(dict.fromkeys(
            (est.get("pendencias") or []) +
            ["%s — aguardando definição (produtor)" % rotulo]))

    def _perguntar_campo(self, est, campo, msg_normal, msg_reformulada=None):
        """Anti-loop global (V2.1). Antes de perguntar por um campo, verifica
        quantas vezes a pergunta já foi feita sem avanço: 0 -> pergunta
        normal; 1 -> REFORMULAÇÃO (usa os dados já fornecidos, nunca repete
        o texto idêntico); >= 2 -> marca PENDENTE_HUMANO, NÃO pergunta de
        novo e o fluxo avança. Retorna (deve_perguntar, mensagem).
        RENATA V2.2.2 — registra o campo perguntado em `ultima_pergunta`:
        é o contexto que decide como "2h" será interpretado na resposta."""
        # V2.3.1 — nunca reperguntar campo já respondido (P0): se o
        # estado já tem o dado (resposta neste turno, parceiro da
        # combinada, espontâneo), a pergunta não sai e o anti-loop
        # não é consumido nem vira pendência humana.
        _respondido = {
            "data": bool(est.get("data") or est.get("data_indefinida")),
            "local": bool(est.get("local") or est.get("local_regiao")
                          or est.get("em_casa")),
            "cidade_bairro": bool(est.get("cidade") or est.get("bairro")),
            "horario": bool(est.get("horario")),
            "duracao": bool(est.get("duracao")),
            "tipo_evento": bool(est.get("tipo_evento")),
            "estilos": bool(est.get("estilos")),
            "integrantes": bool(
                est.get("integrantes")
                or est.get("formacao_preferencia")
                or est.get("formacao_preferencia_solicitada")),
            "endereco": bool(est.get("endereco")),
            "local_tipo": est.get("local_tipo") in (
                "residencia", "estabelecimento"),
        }
        if _respondido.get(campo):
            return False, None
        # V2.3.2 — decisão única de perguntas por turno (parecer do
        # marketing 12/12/2026): campo já perguntado NESTE turno
        # (sozinho ou como parceiro da combinada) não é perguntado de
        # novo no mesmo turno — combinada horário+duração nunca é
        # seguida de "que horas começa?" antes da resposta.
        if est.get("turno", 0) > 0 \
                and est.get("ultima_pergunta_turno") == est.get("turno", 0) \
                and campo in (est.get("perguntas_combinadas") or []):
            return False, None
        est["ultima_pergunta"] = campo
        cont = (est.get("perguntas_repetidas") or {}).get(campo, 0)
        # V2.2.4 — conteúdo explicativo já apresentado NÃO se repete: a
        # introdução da formação foi mandada DUAS vezes para a Kamily
        # (teste 3 ao vivo, 11/12/2026) porque o "Certo" dela zerava o
        # contador do anti-loop e a próxima pergunta voltava com a
        # introdução. Uma vez apresentada, a pergunta usa a reformulação.
        apresentados = est.setdefault("conteudos_apresentados", [])
        if campo == "integrantes" and "formacao_intro" in apresentados \
                and cont < 2:
            est.setdefault("perguntas_repetidas", {})[campo] = min(cont + 1, 2)
            est["ultima_pergunta_turno"] = est.get("turno", 0)
            return True, (msg_reformulada if msg_reformulada is not None
                          else msg_normal)
        if cont == 0:
            est.setdefault("perguntas_repetidas", {})[campo] = 1
            if campo == "integrantes" and "formacao_intro" not in apresentados:
                apresentados.append("formacao_intro")
            est["ultima_pergunta_turno"] = est.get("turno", 0)
            return True, self._combinar_pergunta(est, campo, msg_normal)
        if cont == 1:
            est["perguntas_repetidas"][campo] = 2
            est["ultima_pergunta_turno"] = est.get("turno", 0)
            return True, (msg_reformulada if msg_reformulada is not None
                          else msg_normal)
        # V2.3.2 — data parcial: o trio da abertura + a confirmação do
        # mês consomem o anti-loop antes de o cliente responder o mês
        # (ele pode responder local/cidade no meio). Uma confirmação
        # leve extra do mês é permitida; depois, pendência humana.
        if campo == "data" and (est.get("data_parcial") or {}).get("dia") \
                and not est.get("data_mes_reperguntado"):
            est["data_mes_reperguntado"] = True
            est["ultima_pergunta_turno"] = est.get("turno", 0)
            return True, msg_normal
        self._marcar_pendente_humano(est, campo)
        return False, None

    def _combinar_pergunta(self, est, campo, msg):
        """RENATA V2.3 — perguntas combinadas (instrução direta do
        Adilson, 11/12/2026 ~22:57): nada de ping-pong uma a uma.
        Abertura vaga: trio data+local+horário numa mensagem só
        ("me fala a data, local e horário do evento por gentileza?").
        Demais pares complementares até 2: ocasião+data, horário+
        duração, local+cidade/bairro, estilos+formação. (Ambiente+som
        e público saíram do fluxo — são do Alex.) Resposta parcial:
        o campo que faltou é reperguntado sozinho (reformulação,
        cont==1 não combina de novo). O parceiro conta como perguntado
        no anti-loop e vai em perguntas_combinadas p/ o contexto do
        Luna aproveitar a resposta multi-campo integralmente."""
        pr = est.setdefault("perguntas_repetidas", {})

        def _pendente(c):
            if pr.get(c, 0) > 0:
                return False
            if c == "tipo_evento":
                return not est.get("tipo_evento") and _campo_pendente(est, c)
            if c == "cidade_bairro":
                return not est.get("cidade") and not est.get("bairro")
            if c == "local":
                return (not est.get("local") and not est.get("local_regiao")
                        and _campo_pendente(est, c))
            if c == "integrantes":
                return (not est.get("integrantes")
                        and not est.get("formacao_preferencia")
                        and not est.get("formacao_preferencia_solicitada")
                        and _campo_pendente(est, c))
            return _campo_pendente(est, c)

        def _registrar(campos):
            # O parceiro NÃO consome o anti-loop: se a resposta for
            # parcial, o campo que faltou é perguntado sozinho depois
            # (regra do Adilson), com o anti-loop dele intacto.
            est["perguntas_combinadas"] = list(campos)
            est["ultima_pergunta_parceiro"] = campos[1] if len(campos) > 1 else None

        est["perguntas_combinadas"] = [campo]
        est["ultima_pergunta_parceiro"] = None
        # Trio principal na abertura.
        if campo == "data" and _pendente("local") and _pendente("horario"):
            _registrar(["data", "local", "horario"])
            return ("Me fala a data, local e horário do evento, "
                    "por gentileza? 😊")
        # V2.3.2 — dia já informado: a combinada confirma só o mês
        # ("E dia 31 é agora de dezembro mesmo?"), nunca repergunta a
        # data do zero ignorando o componente já dado.
        _parcial = est.get("data_parcial") or {}
        if _parcial.get("dia") and not _parcial.get("mes") \
                and not est.get("data"):
            _mes = _parcial.get("mes_sugerido") or datetime.now().month
            _confirma_mes = ("E dia %d é agora de %s mesmo?"
                             % (_parcial["dia"], _nome_mes(_mes)))
            est["data_mes_perguntado_turno"] = est.get("turno", 0)
        else:
            _confirma_mes = "E a data%s?" % _voc(est)
        pares = {
            "data": ("tipo_evento", MSG_TIPO + "\n\n" + _confirma_mes),
            "tipo_evento": ("data", msg + "\n\n" + _confirma_mes),
            "local": ("cidade_bairro",
                      "Qual o nome do local do evento? E em qual "
                      "cidade e bairro ele fica?"),
            "horario": ("duracao",
                        msg + "\n\nE quanto tempo de show? "
                        "(1h, 1h30, 2h, 2h30 ou 3h)"),
            "estilos": ("integrantes",
                        msg + "\n\nE a formação: mais compacta ou "
                        "banda completa?"),
        }
        if campo in pares:
            parceiro, combinada = pares[campo]
            if _pendente(parceiro):
                _registrar([campo, parceiro])
                if parceiro == "integrantes":
                    apresentados = est.setdefault(
                        "conteudos_apresentados", [])
                    if "formacao_intro" not in apresentados:
                        apresentados.append("formacao_intro")
                return combinada
        return msg

    def _pergunta_adiada(self, est, campo):
        """V2.2.5 — a pergunta do campo foi feita no turno imediatamente
        anterior E o cliente respondeu com um campo POSTERIOR ao
        perguntado (resposta "para frente" — ex.: horário enquanto o
        local estava pendente): adiar (não re-perguntar agora). Evita a
        duplicação do Bug 6 (pergunta de endereço 2x em turnos seguidos:
        MSG_LOCAL e logo depois MSG_LOCAL_REFORM). Resposta tardia a
        pergunta antiga (tipo, data) ou repetição do mesmo campo NÃO
        adia: o fluxo pergunta o campo pendente (C01/S02 — reinício;
        V2.1-02 — "na balrom"; C06 — "Dia 20/12/2026" com local
        pendente). No turno seguinte o anti-loop reformula normalmente
        — o adiamento vale só para o turno imediato."""
        if est.get("ultima_pergunta") != campo:
            return False
        if est.get("ultima_pergunta_turno") \
                != est.get("turno", 0) - 1:
            return False
        idx_campo = _CAMPO_ORDEM.get(campo, 99)
        for f in (est.get("campos_turno") or []):
            if _CAMPO_ORDEM.get(f, 99) > idx_campo:
                return True
        return False

    def _pode_apresentar_candidato(self, est, cand, texto_local):
        """V2.2.5 — pre-send check (2ª barreira, item 03): antes de
        apresentar um candidato do Maps, confirma que o local (ou a
        região) ainda é o buscado, não foi validado no meio do caminho
        e a geração é a atual. Com a busca síncrona no mesmo turno isso
        quase sempre é verdade — é defesa em profundidade contra
        apresentar um candidato de uma busca superada (a 1ª barreira é
        o bloqueio da extração de lixo, que nunca deixa o local mudar
        sem evidência)."""
        if est.get("local_validado"):
            return False
        if not est.get("local") and not est.get("local_regiao"):
            return False
        alvo = _normalizar(texto_local or "")
        if _normalizar(est.get("local") or "") != alvo \
                and _normalizar(est.get("local_regiao") or "") != alvo:
            return False
        if cand.get("_geracao") is not None \
                and cand.get("_geracao") != est.get("local_busca_geracao", 0):
            return False
        return True

    # -- busca de local (lugares.py, RENATA V2.1) ---------------------------
    # Import lazy (try/except a cada uso): o módulo pode não existir ou
    # estar desabilitado — nesse caso o fluxo segue sem busca, nunca trava.
    def _buscar_local_candidato(self, texto_local, cidade=None, bairro=None,
                                est=None, texto_original=None,
                                mensagem_disparo=None):
        """Busca o estabelecimento no Places. A cidade/bairro conhecida vira
        CONTEXTO da consulta ("Pub Pizza, Camaragibe") — sem limitar a
        Recife. Retorna (candidato, registro): o registro traz texto
        original, nome extraído, cidade de referência, consulta enviada,
        resultado e motivo para não pesquisar (V2.2.3 — o motivo é o dado
        mais valioso do log: nos testes ao vivo a busca nunca aconteceu e
        não havia como distinguir "nunca chamado" de "chamado e falhou").
        V2.2.5 (item 02): o registro também traz `mensagem_disparo` — a
        mensagem do cliente que disparou a busca — para rastrear a origem
        de cada consulta ao Maps."""
        # RENATA V2.3 — resposta de ambiente ("salão de festa do
        # prédio") NUNCA vira busca no Maps: é tipo de espaço, não
        # estabelecimento.
        if _local_generico(texto_local or ""):
            return None, {"texto_original": texto_original,
                          "nome_extraido": texto_local,
                          "cidade_referencia": cidade,
                          "bairro_referencia": bairro,
                          "consulta_enviada": None, "resultado": None,
                          "confirmacao_cliente": None,
                          "motivo_sem_pesquisa": "ambiente_generico",
                          "mensagem_disparo": mensagem_disparo}
        partes = [texto_local]
        if bairro:
            partes.append(bairro)
        if cidade:
            # V2.3.2 — verificação 1 (antes da busca): cidade + UF
            # conhecidas entram na consulta.
            uf_ref = (est or {}).get("uf") if est is not None else None
            partes.append("%s, %s" % (cidade, uf_ref) if uf_ref else cidade)
        elif est is not None:
            # V2.2.4 — busca sem contexto geográfico: preferir a região
            # usual (Recife) como PREFERÊNCIA inicial, nunca como
            # restrição — o Places ordena os resultados de Recife
            # primeiro, mas continua podendo devolver outros lugares.
            partes.append("Recife, PE")
        consulta = ", ".join(partes)
        # V2.3.4: limite de tentativas — mesma consulta nunca repete;
        # no máximo 3 buscas por atendimento (depois, local pendente
        # pro Alex e o fluxo prossegue).
        if est is not None:
            _buscas = est.setdefault("maps_buscas", [])
            if consulta in _buscas or len(_buscas) >= 3:
                registro_lim = {"texto_original": texto_original,
                                "nome_extraido": texto_local,
                                "cidade_referencia": cidade,
                                "bairro_referencia": bairro,
                                "consulta_enviada": None,
                                "resultado": None,
                                "confirmacao_cliente": None,
                                "motivo_sem_pesquisa": "limite_tentativas",
                                "mensagem_disparo": mensagem_disparo}
                _registrar_places(est, registro_lim)
                return None, registro_lim
            _buscas.append(consulta)
        registro = {"texto_original": texto_original,
                    "nome_extraido": texto_local,
                    "cidade_referencia": cidade,
                    "bairro_referencia": bairro,
                    "consulta_enviada": consulta, "resultado": None,
                    "confirmacao_cliente": None,
                    "motivo_sem_pesquisa": None,
                    "mensagem_disparo": mensagem_disparo}
        if est is not None:
            # V2.2.4 — geração da busca: cada pesquisa ganha um número;
            # a confirmação só vale para a geração atual — uma resposta
            # atrasada da primeira consulta NUNCA sobrescreve dados de
            # uma pesquisa mais recente.
            est["local_busca_geracao"] = est.get("local_busca_geracao", 0) + 1
        try:
            import lugares as _lugares
            if hasattr(_lugares, "buscar_local_com_motivo"):
                resultados, motivo = _lugares.buscar_local_com_motivo(consulta)
            else:
                resultados = _lugares.buscar_local(consulta)
                motivo = None if resultados else "sem_resultados"
        except Exception:
            registro["motivo_sem_pesquisa"] = "excecao_import"
            if est is not None:
                _registrar_places(est, registro)
            return None, registro
        if not resultados:
            registro["motivo_sem_pesquisa"] = motivo or "sem_resultados"
            if est is not None:
                _registrar_places(est, registro)
            return None, registro
        # V2.2.4 — localidade NÃO é estabelecimento: descarta resultados
        # que são só a cidade (teste 2: "Camaragibe" apresentada como
        # espaço; teste 3: "Ipojuca" substituiu a Praia de Muro Alto).
        # Se só restar a cidade, não há candidato — o fluxo pede o
        # estabelecimento (pendência para o produtor).
        cidade_ref = _normalizar(cidade or "")
        filtrados = [r for r in resultados
                     if not cidade_ref
                     or _normalizar(r.get("nome", "")) != cidade_ref]
        if not filtrados:
            registro["motivo_sem_pesquisa"] = "somente_cidade"
            registro["resultado"] = {
                "nome": resultados[0].get("nome"),
                "endereco": resultados[0].get("endereco"),
                "cidade": resultados[0].get("cidade"),
                "bairro": resultados[0].get("bairro"),
                "uf": resultados[0].get("uf"),
                "n_resultados": len(resultados)}
            if est is not None:
                _registrar_places(est, registro)
            return None, registro
        # V2.3.2 — trava geográfica (verificações 2 e 3 do parecer do
        # marketing 12/12/2026): candidato cuja cidade diverge da
        # informada pelo cliente NÃO é apresentado como confirmação
        # simples (caso real: Muro Alto Eventos em Quatro Barras-PR
        # para cliente de Ipojuca-PE). Tenta os próximos resultados;
        # sem nenhum compatível, nenhum candidato — o fluxo pede a
        # localização/endereço ou deixa pendente pro Alex (pendente é
        # melhor que errado). Município vizinho só com esclarecimento:
        # aqui ele é tratado como divergente e nunca gravado direto.
        if cidade_ref:
            # Ressalva do marketing 12/12/2026 (municípios vizinhos ×
            # divergência grosseira): além da cidade, a UF do
            # candidato precisa bater com a UF esperada (a já validada
            # no estado ou PE, região de atuação da banda). Cidade
            # homônima em outro estado ("Santa Cruz" RN p/ cliente
            # PE) e candidato sem cidade mas com UF divergente são
            # divergência grosseira — rejeitados. Município vizinho
            # da RMR (Olinda p/ cliente do Recife) cai em
            # cidade_divergente: esclarecimento, nunca gravação
            # automática.
            uf_esperada = ((est or {}).get("uf") or "PE").upper() \
                if est is not None else "PE"
            compativeis = []
            for r in filtrados:
                cid_cand = _norm_geo(r.get("cidade") or "")
                uf_cand = (r.get("uf") or "").upper()
                if uf_cand and uf_cand != uf_esperada:
                    continue
                if not cid_cand or cid_cand == _norm_geo(cidade) \
                        or cid_cand in _norm_geo(cidade) \
                        or _norm_geo(cidade) in cid_cand:
                    compativeis.append(r)
            if not compativeis:
                registro["motivo_sem_pesquisa"] = "cidade_divergente"
                registro["resultado"] = {
                    "nome": filtrados[0].get("nome"),
                    "endereco": filtrados[0].get("endereco"),
                    "cidade": filtrados[0].get("cidade"),
                    "bairro": filtrados[0].get("bairro"),
                    "uf": filtrados[0].get("uf"),
                    "n_resultados": len(resultados)}
                if est is not None:
                    _registrar_places(est, registro)
                return None, registro
            filtrados = compativeis
        primeiro = dict(filtrados[0])
        # V2.3.4 decisão D: compatibilidade de nome. Nome parcial +
        # cidade desconhecida → não apresentar (pedir cidade antes);
        # nome divergente com cidade conhecida → confirmação
        # proporcional ("nome parecido, confirma pra não errar").
        _tok_busca = {w for w in _normalizar(texto_local or "").split()
                      if len(w) > 2}
        _tok_cand = {w for w in _normalizar(
            primeiro.get("nome") or "").split() if len(w) > 2}
        # Compatibilidade fuzzy: "balrom" × "Ballroom" é o mesmo nome
        # com erro de digitação, não nome divergente.
        import difflib as _difflib
        def _tok_compativel(a, b):
            return a == b or a in b or b in a or \
                _difflib.SequenceMatcher(None, a, b).ratio() >= 0.7
        _casados = sum(1 for a in _tok_busca
                       if any(_tok_compativel(a, b) for b in _tok_cand))
        _overlap = (_casados / len(_tok_busca) if _tok_busca else 1.0)
        primeiro["_nome_overlap"] = round(_overlap, 2)
        if _overlap < 0.5 and not cidade:
            registro["motivo_sem_pesquisa"] = "nome_parcial_sem_cidade"
            registro["resultado"] = {
                "nome": primeiro.get("nome"),
                "endereco": primeiro.get("endereco"),
                "cidade": primeiro.get("cidade"),
                "bairro": primeiro.get("bairro"),
                "uf": primeiro.get("uf"),
                "n_resultados": len(resultados)}
            if est is not None:
                _registrar_places(est, registro)
            return None, registro
        primeiro["_nome_divergente"] = _overlap <= 0.5
        primeiro["_geracao"] = (est.get("local_busca_geracao", 0)
                                if est is not None else 0)
        registro["resultado"] = {
            "nome": primeiro.get("nome"), "endereco": primeiro.get("endereco"),
            "cidade": primeiro.get("cidade"), "bairro": primeiro.get("bairro"),
            "uf": primeiro.get("uf"),
            "n_resultados": len(resultados)}
        if est is not None:
            _registrar_places(est, registro)
        return primeiro, registro

    def _mensagem_confirmacao_local(self, candidato):
        try:
            import lugares as _lugares
            return _lugares.mensagem_confirmacao_local(candidato)
        except Exception:
            return None

    def _interpretar_confirmacao_local(self, texto):
        try:
            import lugares as _lugares
            return _lugares.interpretar_resposta_confirmacao(texto)
        except Exception:
            return None

    # -- entrada ------------------------------------------------------------
    def processar(self, contato, mensagem_id, texto, agora=None,
                  citacao=None):
        """Ponto único de entrada (RENATA V2): dedupe no SQLite (defesa em
        profundidade — o estado em memória já dedupa) e caminho único de
        saída por validar_saida(), para nenhum preço vazar ao cliente.
        V2.2.3 — serializado pela trava de concorrência (ver __init__).
        V2.3 — `citacao`: mensagem citada pelo cliente (contexto do
        WhatsApp), dict {"texto": ..., "id": ...} ou texto puro; uma
        confirmação curta citando a mensagem do candidato confirma o
        local, e o Luna recebe o conteúdo citado no contexto."""
        with self._lock:
            return self._processar_trancado(contato, mensagem_id, texto,
                                            agora=agora, citacao=citacao)

    def _processar_trancado(self, contato, mensagem_id, texto, agora=None,
                            citacao=None):
        if self.store is not None and mensagem_id:
            try:
                if self.store.is_processed(mensagem_id):
                    est = self._estado(contato)
                    return {"acao": "ignorar_duplicada", "mensagens": [],
                            "estado": est}
            except Exception:
                pass
        res = self._processar_interno(contato, mensagem_id, texto,
                                      agora=agora, citacao=citacao)
        # V2.4 — Luna condutora: decide/escreve a parte conversacional;
        # o código autoriza (ver _aplicar_condutora). Fora da fase
        # "condutora", o roteiro V2.3.4 segue intacto (rollback).
        res = self._aplicar_condutora(contato, texto, res, agora=agora)
        # Condição C (marketing 12/12): origem de CADA resposta —
        # luna_condutora | luna_regenerada | contingencia |
        # deterministica | intervencao_humana | bloqueada/cancelada.
        if "origem_resposta" not in res:
            _acao = res.get("acao") or ""
            if _acao in ("suspenso_humano", "suspenso_produtor",
                         "suspenso_desistencia"):
                res["origem_resposta"] = "intervencao_humana"
            elif _acao.startswith(("ignorar", "suspenso")):
                res["origem_resposta"] = "bloqueada/cancelada"
            else:
                res["origem_resposta"] = "deterministica"
            if self.condutora_metricas is not None:
                self.condutora_metricas.registrar_origem(
                    res["origem_resposta"])
        if res.get("mensagens"):
            # V2.3.1 — nunca duas mensagens idênticas no mesmo turno
            # (pergunta duplicada, P0): dedupe preservando a ordem.
            res["mensagens"] = list(dict.fromkeys(res["mensagens"]))
            res["mensagens"] = validar_saida(
                res["mensagens"], res.get("estado") or {})
        # RENATA V2.3 — histórico completo: as mensagens da Renata também
        # entram no histórico (antes só as do cliente — o Luna não sabia
        # o que a Renata tinha perguntado/apresentado, e a confirmação
        # por citação não tinha referência). Registra o que foi
        # efetivamente enviado (pós validar_saida).
        est = res.get("estado")
        if est is not None and res.get("mensagens"):
            momento = (agora or datetime.now()).isoformat()
            for msg in res["mensagens"]:
                est.setdefault("historico", []).append(
                    {"de": "renata", "texto": msg, "em": momento})
            self.salvar()
        return res

    # -- V2.4 Luna condutora ------------------------------------------------
    _ACOES_PROTEGIDAS_CONDUTORA = {
        # Código manda integralmente (fronteira, silêncio, estruturado):
        "encaminhar_pos_fechamento", "encerrar_desistencia",
        "recusar_confidencial", "ignorar_pessoal", "aguardar_contrato",
        "encaminhar_humano", "oferecer_humano",
        "encaminhar_desconto_produtor", "confirmar_conflito_tempo",
        "confirmar_local", "esclarecer_data", "esclarecer_tempo",
        "confirmar_mes", "pedir_localizacao", "aguardar_cliente",
        "aguardar_local", "aguardar_cidade_bairro",
    }
    _ACOES_FECHAMENTO_CONDUTORA = {"encaminhar_produtor", "concluido"}

    def _fase_condutora(self):
        cfg = self.llm_config or {}
        return bool(_CONDUTORA_DISPONIVEL and cfg.get("enabled")
                    and (cfg.get("fase") or "") == "condutora"
                    and (self.llm is not None
                         or str(cfg.get("api_key") or "").strip()))

    def _aplicar_condutora(self, contato, texto, res, agora=None):
        """V2.4 — a Luna decide e escreve a parte conversacional do
        turno; o código autoriza a ação e valida a mensagem. O motor
        determinístico já rodou (dados validados, agenda, Maps, vídeo,
        resumo, handoff): as mensagens dele são o fallback seguro e as
        partes estruturadas (link/resumo/ficha) nunca são reescritas.
        Fora da fase "condutora" devolve `res` intacto (rollback)."""
        if not self._fase_condutora():
            return res
        acao = res.get("acao") or ""
        msgs = res.get("mensagens") or []
        est = res.get("estado") or {}
        if not msgs or acao.startswith(("ignorar", "suspenso")) \
                or acao in self._ACOES_PROTEGIDAS_CONDUTORA:
            return res
        metricas = self.condutora_metricas
        agora = agora or datetime.now()

        def _auditar(registro):
            try:
                log = est.setdefault("log_condutora", [])
                log.append(registro)
                del log[:-50]
            except Exception:
                pass

        # B6 — instrução indevida: o código conduz este turno.
        if detectar_instrucao_indevida(texto):
            metricas.injecoes_barradas += 1
            _auditar({"em": agora.isoformat(), "acao_codigo": acao,
                      "status": "injecao_barrada_codigo_conduz",
                      "origem_resposta": "deterministica"})
            res["origem_resposta"] = "deterministica"
            metricas.registrar_origem("deterministica")
            return res

        fechamento = acao in self._ACOES_FECHAMENTO_CONDUTORA
        estruturadas = [m for m in msgs
                        if "http" in m or "NOVO LEAD" in m
                        or ("📅" in m and "🎤" in m)]
        conversacionais = [m for m in msgs if m not in estruturadas]
        campos_confirmados = [
            c for c in ("tipo_evento", "data", "local", "cidade",
                        "bairro", "horario", "duracao", "estilos",
                        "integrantes", "formacao_preferencia")
            if est.get(c) not in (None, [], "")]
        # Formação respondida via preferência também confirma o campo.
        if est.get("formacao_preferencia") \
                and "integrantes" not in campos_confirmados:
            campos_confirmados.append("integrantes")
        faltantes = [c for c in CAMPOS_ESTADO
                     if _campo_pendente(est, c)
                     and c not in ("som_no_local", "ambiente", "publico",
                                   "nome", "endereco")]
        estado_validado = {
            c: est.get(c) for c in (
                "tipo_evento", "ocasiao_informada", "data", "horario",
                "duracao", "termino", "local", "cidade", "bairro",
                "ponto_referencia", "estilos", "integrantes",
                "formacao_preferencia", "situacao_agenda")
            if est.get(c) not in (None, [], "")}
        historico = est.get("historico") or []
        ultima_renata = next(
            (m.get("texto") for m in reversed(historico)
             if m.get("de") == "renata"), None)
        links = []
        for m in msgs:
            links.extend(re.findall(r"https?://[^\s]+", m))
        contexto = {
            "historico": historico[-10:],
            "estado_validado": estado_validado,
            "genero": est.get("genero"),
            "perfil_tom": est.get("perfil_tom"),
            "campos_faltantes": faltantes,
            "acao_sugerida": acao,
            "mensagens_roteiro": conversacionais or msgs,
        }
        ctx_validacao = {
            "genero": est.get("genero"),
            "campos_confirmados": campos_confirmados,
            "links_permitidos": links,
            "ultima_mensagem_renata": ultima_renata,
        }
        n_historico_antes = len(historico)
        orientacao = None
        for tentativa in (1, 2):
            registro = decidir_condutora(
                texto, contexto=contexto, provider=self.llm,
                config=self.llm_config, orientacao=orientacao)
            metricas.registrar_chamada(registro, contato=contato)
            status = registro.get("status")
            decisao = registro.get("decisao")
            if status == "vazia" and tentativa == 1:
                # B8: resposta vazia tenta uma vez.
                metricas.regeneracoes += 1
                orientacao = ("Sua resposta veio vazia. Decida e "
                              "escreva a mensagem.")
                continue
            if status != "ok" or decisao is None:
                metricas.contingencias += 1
                _auditar({"em": agora.isoformat(), "acao_codigo": acao,
                          "status": "contingencia_" + str(status),
                          "origem_resposta": "contingencia",
                          "latencia_ms": registro.get("latencia_ms")})
                res["origem_resposta"] = "contingencia"
                metricas.registrar_origem("contingencia")
                return res
            # B7 — validação de contexto imediatamente antes do envio:
            # Alex assumiu / bloqueado / mensagem nova durante a
            # geração => descarta; controle duvidoso = silêncio (B8).
            historico_agora = est.get("historico") or []
            if not self._fase_condutora():
                # Condição A (rollback): condutora desligada durante a
                # geração => resposta pendente dela é CANCELADA e vale
                # o comportamento V2.3.4 (roteiro determinístico).
                metricas.canceladas_rollback += 1
                _auditar({"em": agora.isoformat(), "acao_codigo": acao,
                          "status": "cancelada_rollback",
                          "origem_resposta": "deterministica",
                          "decisao": decisao})
                res["origem_resposta"] = "deterministica"
                metricas.registrar_origem("deterministica")
                return res
            if est.get("humano_ativo") or est.get("bloqueado") \
                    or len(historico_agora) != n_historico_antes:
                metricas.silencios_seguranca += 1
                _auditar({"em": agora.isoformat(), "acao_codigo": acao,
                          "status": "descartada_contexto_mudou",
                          "decisao": decisao})
                metricas.registrar_origem("bloqueada/cancelada")
                return {"acao": "suspenso_contexto_condutora",
                        "mensagens": [], "estado": est,
                        "origem_resposta": "bloqueada/cancelada"}
            motivos = []
            msg = decisao["mensagem_proposta"]
            ok_msg, motivos_msg = validar_mensagem_condutora(
                msg, ctx_validacao)
            motivos.extend(motivos_msg)
            # Autorização da ação pelo código.
            acao_prop = decisao["acao_proposta"]
            if decisao["nivel_confianca"] < 0.5:
                motivos.append("confianca_baixa")
            if acao_prop in ("fechar", "apresentar_video") \
                    and not fechamento:
                motivos.append("acao_nao_autorizada:" + acao_prop)
            if acao_prop == "encaminhar_humano":
                motivos.append("acao_nao_autorizada:encaminhar_humano")
            if acao_prop in ("nao_perguntar", "aguardar"):
                if fechamento:
                    motivos.append("acao_nao_autorizada:" + acao_prop)
                if "?" in msg:
                    motivos.append("nao_perguntar_com_pergunta")
            if acao_prop == "perguntar":
                if "?" not in msg:
                    motivos.append("perguntar_sem_pergunta")
                permitidas = set(faltantes) | {
                    est.get("ultima_pergunta"),
                    est.get("ultima_pergunta_parceiro")} | set(
                    est.get("perguntas_combinadas") or [])
                for campo in decisao["perguntas_necessarias"]:
                    if campo not in permitidas:
                        motivos.append(
                            "pergunta_campo_nao_pendente:" + campo)
            if motivos:
                metricas.registrar_rejeicao(motivos)
                _auditar({"em": agora.isoformat(), "acao_codigo": acao,
                          "status": "rejeitada", "motivos": motivos,
                          "decisao": decisao,
                          "latencia_ms": registro.get("latencia_ms")})
                if tentativa == 1:
                    metricas.regeneracoes += 1
                    orientacao = (
                        "Motivos da rejeição: %s. Corrija sem quebrar "
                        "nenhuma trava." % ", ".join(motivos))
                    continue
                metricas.contingencias += 1
                res["origem_resposta"] = "contingencia"
                metricas.registrar_origem("contingencia")
                return res
            # Aceita: monta a saída preservando o estruturado do código.
            metricas.aceitas += 1
            if fechamento:
                metricas.registrar_encaminhamento(
                    "fechamento:" + decisao["intencao"])
                novas = [msg] + [m for m in msgs if m != msg]
            elif acao_prop in ("nao_perguntar", "aguardar"):
                # Adia a pergunta sem consumir o anti-loop.
                campo = est.get("ultima_pergunta")
                cont = (est.get("perguntas_repetidas") or {}).get(
                    campo, 0)
                if campo and cont > 0:
                    est["perguntas_repetidas"][campo] = cont - 1
                novas = [msg]
            elif acao_prop == "responder_duvida" and "?" not in msg \
                    and conversacionais:
                # B3: responde a dúvida e emenda a coleta do código.
                novas = [msg, conversacionais[-1]] + estruturadas
            else:
                novas = [msg] + estruturadas
            origem = ("luna_condutora" if tentativa == 1
                      else "luna_regenerada")
            _auditar({"em": agora.isoformat(), "acao_codigo": acao,
                      "status": "aceita", "decisao": decisao,
                      "origem_resposta": origem,
                      "latencia_ms": registro.get("latencia_ms")})
            metricas.registrar_origem(origem)
            res = dict(res)
            res["mensagens"] = novas
            res["condutora"] = decisao
            res["origem_resposta"] = origem
            return res
        return res

    def processar_midia(self, contato, mensagem_id, tipo_midia, agora=None):
        """RENATA V2 — áudio/foto/vídeo/documento: o webhook trata mídia, mas
        a Renata NÃO interpreta o conteúdo. Pede o conteúdo por escrito e
        registra a pendência, sem inventar interpretação. Retorna o mesmo
        formato de processar()."""
        agora = agora or datetime.now()
        est = self._estado(contato)
        if self.ativacao_em and agora < self.ativacao_em - timedelta(minutes=15):
            return {"acao": "ignorar_pre_ativacao", "mensagens": [],
                    "estado": est}
        if est.get("bloqueado"):
            return {"acao": "ignorar_bloqueado", "mensagens": [],
                    "estado": est}
        if mensagem_id in est["processados"]:
            return {"acao": "ignorar_duplicada", "mensagens": [], "estado": est}
        est["processados"].append(mensagem_id)
        if self.store is not None:
            try:
                self.store.mark_processed(mensagem_id, contato)
            except Exception:
                pass
        est["historico"].append({"de": "cliente",
                                 "texto": "[mídia: %s]" % (tipo_midia or "?"),
                                 "em": agora.isoformat()})
        est["ultima_atividade"] = agora.isoformat()
        if est["humano_ativo"]:
            return {"acao": "suspenso_humano", "mensagens": [], "estado": est}
        if est.get("encaminhado_alex"):
            return {"acao": "suspenso_produtor", "mensagens": [], "estado": est}
        pend = "mídia recebida (%s) — conteúdo não interpretado, aguardando texto" % (
            tipo_midia or "mídia")
        est["pendencias"] = list(dict.fromkeys(
            (est.get("pendencias") or []) + [pend]))
        self.salvar()
        return {"acao": "encaminhar_midia_humano",
                "mensagens": validar_saida([msg_midia(tipo_midia)], est),
                "estado": est}

    def _processar_interno(self, contato, mensagem_id, texto, agora=None,
                           citacao=None):
        """Processa UMA mensagem recebida (simulação). Retorna dict com:
        acao, mensagens (lista de textos a enviar), estado, ficha (quando gerada)."""
        agora = agora or datetime.now()
        est = self._estado(contato)

        # RENATA V2 — contato bloqueado: não responder nada.
        if est.get("bloqueado"):
            return {"acao": "ignorar_bloqueado", "mensagens": [],
                    "estado": est}

        # Proteção das conversas existentes (36 não lidas no vínculo): a
        # automação só atende mensagens recebidas APÓS a ativação. Mensagem
        # anterior à ativação é ignorada — o contato só entra no atendimento
        # se escrever de novo (mensagem nova, pós-ativação).
        # Tolerância de 15 min (11/12/2026): no plano gratuito do Render o
        # serviço dorme após inatividade e reinicia quando chega uma
        # mensagem; cada reinício cria uma nova marca d'água e a mensagem
        # que acordou o serviço (enviada segundos antes do reinício) cairia
        # como "pré-ativação" e seria descartada — o cliente não receberia
        # resposta. A tolerância aceita mensagens de até 15 min antes da
        # marca — o suficiente para o cold start (~50s) e reentregas da
        # Meta — sem enfraquecer a proteção contra conversas antigas
        # (minutos/horas/dias, não segundos).
        if (self.ativacao_em
                and agora < self.ativacao_em - timedelta(minutes=15)):
            return {"acao": "ignorar_pre_ativacao", "mensagens": [],
                    "estado": est}

        # Proteção contra mensagens duplicadas (seção 9).
        if mensagem_id in est["processados"]:
            return {"acao": "ignorar_duplicada", "mensagens": [], "estado": est}
        est["processados"].append(mensagem_id)
        # RENATA V2 — dedupe também no SQLite (defesa em profundidade:
        # sobrevive a reinício mesmo antes de salvar()).
        if self.store is not None:
            try:
                self.store.mark_processed(mensagem_id, contato)
            except Exception:
                pass
        # RENATA V2.2.5 — contador de turnos (guarda de pergunta adiada,
        # Bug 6): cada mensagem processada é um turno.
        est["turno"] = est.get("turno", 0) + 1
        est["historico"].append({"de": "cliente", "texto": texto,
                                 "em": agora.isoformat()})
        # A última atividade ANTERIOR a esta mensagem (o reengagement por
        # tempo compara com ela — depois desta linha ela já é "agora").
        ultima_anterior = est.get("ultima_atividade")
        est["ultima_atividade"] = agora.isoformat()

        info = extrair(texto, referencia=agora,
                       pergunta=est.get("ultima_pergunta"),
                       pergunta_parceiro=est.get(
                           "ultima_pergunta_parceiro"))

        # Ressalva do marketing 12/12/2026 (fallback conservador): com
        # o Luna indisponível, o determinístico conduz — mas os campos
        # numéricos sensíveis passam pela MESMA barreira de evidência
        # da validação central. O fallback nunca grava com permissão
        # maior que o Luna (ex.: "no máximo 35" sem evidência de
        # pessoas não vira público em nenhuma das duas camadas).
        if _suporte_textual_llm is not None:
            _ctx_evidencia = {
                "ultima_pergunta": est.get("ultima_pergunta"),
                "perguntas_combinadas": est.get("perguntas_combinadas"),
            }
            for _campo_num in ("publico", "integrantes", "duracao"):
                # V2.3.4: duração derivada de intervalo informado
                # ("das 22h às 23h" = 1h) tem evidência no próprio
                # intervalo — a barreira textual não a derruba.
                if _campo_num == "duracao" and info.get(
                        "intervalo_informado"):
                    continue
                if info.get(_campo_num) is not None and \
                        not _suporte_textual_llm(
                            _campo_num, info[_campo_num], texto, "",
                            contexto=_ctx_evidencia):
                    info.pop(_campo_num, None)
                    if _campo_num == "publico":
                        info.pop("publico_aproximado", None)
                        info.pop("publico_maximo", None)

        # RENATA V2.2.4 — modelo de linguagem, FASES do marketing
        # (11/12/2026): Fase 1 "observacao" (shadow mode — o modelo
        # interpreta mas NÃO modifica a conversa; a comparação com o
        # resultado determinístico vai para log_llm_shadow); Fase 2
        # "controlada" (ativação controlada, só números autorizados) e
        # Fase 3 "homologacao" (homologação definitiva) mesclam como
        # hoje. O modelo só interpreta (gírias, erros de digitação,
        # intenções, correções, respostas curtas, preferências,
        # ambiguidades). O código determinístico continua decidindo:
        # validar datas, calcular horários/duração, Agenda, Maps, regras
        # comerciais, handoff ao Alex, resumo a partir de dados validados.
        # Desligado por padrão (RENATA_LLM_ENABLED); sem chave de API não
        # há chamada; qualquer falha (rede, timeout, JSON inválido) cai de
        # volta para o caminho determinístico. A mescla vem ANTES da
        # anáfora, para que uma confirmação anafórica detectada pelo
        # modelo também resolva do histórico.
        # RENATA V2.3 — citação (contexto do WhatsApp): confirmação curta
        # citando a mensagem do candidato do Maps confirma o local
        # (teste ao vivo V2.2.5: "é essa mesma" citando o candidato não
        # era reconhecido). O conteúdo citado também vai ao Luna.
        citacao_texto = None
        if isinstance(citacao, dict):
            citacao_texto = citacao.get("texto") or None
        elif isinstance(citacao, str) and citacao.strip():
            citacao_texto = citacao
        if citacao_texto and est.get("local_candidato") and \
                not est.get("local_validado"):
            cand = est["local_candidato"]
            cit_norm = _normalizar(citacao_texto)
            if _normalizar(cand.get("nome") or "") in cit_norm and \
                    re.search(r"^(é|e|essa|esse|isso|sim|confirmo|"
                              r"exatamente|isso mesmo|é essa|é esse|"
                              r"é sim|perfeito|correto)\b",
                              _normalizar(texto)):
                info["confirmacao_local"] = "sim"
                info.setdefault("confirmacao_citacao", True)

        # RENATA V2.3 — Luna interpreta primeiro, código valida
        # centralmente (evidência, permissões, consistência, regras
        # comerciais). Em "observacao" (produção atual; Fase 2 NÃO
        # autorizada) o Luna só audita — a conversa segue determinística
        # exatamente como na V2.2.5. Em "controlada"/"homologacao" a
        # interpretação validada tem PRIORIDADE e o determinístico vira
        # validador/fallback (nunca sobrescreve o Luna validado).
        # Auditoria completa: TODA chamada gera registro com status
        # explícito — fim da falha silenciosa (a correção de data da 1ª
        # conversa real não gerou registro e ninguém soube por quê).
        if _LLM_DISPONIVEL and interpretar_llm_auditado is not None:
            campos_faltantes = [c for c in CAMPOS_ESTADO
                                if _campo_pendente(est, c)
                                and c not in ("som_no_local", "ambiente",
                                              "publico")]
            estado_conhecido = {
                c: est.get(c) for c in (
                    "tipo_evento", "ocasiao_informada", "data", "horario",
                    "duracao", "local", "cidade", "bairro", "endereco",
                    "local_regiao", "estilos", "integrantes",
                    "formacao_preferencia")
                if est.get(c) not in (None, [], "")}
            ultima_pergunta_ctx = est.get("ultima_pergunta")
            if est.get("perguntas_combinadas"):
                ultima_pergunta_ctx = "+".join(
                    est["perguntas_combinadas"])
            resultado_llm = interpretar_llm_auditado(
                texto,
                contexto={
                    "ultima_pergunta": ultima_pergunta_ctx,
                    "historico": (est.get("historico") or [])[-8:],
                    "campos_faltantes": campos_faltantes,
                    "mensagem_citada": citacao_texto,
                    "estado_conhecido": estado_conhecido,
                },
                provider=self.llm, config=self.llm_config)
            proposta = resultado_llm.get("proposta")
            status_llm = resultado_llm.get("status") or "falha_comunicacao"
            fase_llm = ((self.llm_config or {}).get("fase")
                        or "observacao")
            registro = {
                "em": agora.isoformat(),
                "mensagem": texto,
                "mensagem_citada": citacao_texto,
                "ultima_pergunta": ultima_pergunta_ctx,
                "fase": fase_llm,
                "status": status_llm,
                "detalhe": resultado_llm.get("detalhe"),
                "latencia_ms": resultado_llm.get("latencia_ms"),
                "proposta_llm": proposta,
                "resultado_deterministico": {
                    k: info.get(k) for k in sorted(info)
                    if info.get(k) is not None},
                "comparacao": _comparar_proposta_llm(info, proposta or {}),
            }
            aplicados, rejeitados, repeticoes, fallback = [], {}, [], []
            if proposta and fase_llm in ("controlada", "homologacao",
                                         "condutora") \
                    and validar_central is not None \
                    and mesclar_prioridade is not None:
                contexto_llm = {
                    "mensagem_citada": citacao_texto,
                    "historico": (est.get("historico") or [])[-8:],
                    "ultima_pergunta": est.get("ultima_pergunta"),
                    "perguntas_combinadas": est.get("perguntas_combinadas"),
                    "ultima_pergunta_turno": est.get(
                        "ultima_pergunta_turno"),
                    "turno": est.get("turno"),
                    "local_candidato": est.get("local_candidato"),
                    "data_parcial": est.get("data_parcial"),
                }
                aceita, rejeitados, repeticoes = validar_central(
                    proposta, texto, contexto=contexto_llm,
                    estado=est, referencia=agora)
                info, aplicados, fallback = mesclar_prioridade(
                    info, aceita, texto, contexto=contexto_llm,
                    estado=est)
                for campo in aplicados:
                    est.setdefault("campo_origem", {})[campo] = "llm"
                registro["campos_aplicados_llm"] = aplicados
                registro["campos_rejeitados"] = rejeitados
                registro["repeticoes_contexto"] = repeticoes
                registro["campos_fallback"] = fallback
            # Contadores p/ /health + falhas seguidas (fallback
            # conservador: Luna fora → determinístico seguro; 3 falhas
            # seguidas viram pendência p/ o produtor, sem inventar dado
            # e sem derrubar a conversa no meio do fluxo).
            if status_llm != "desligado":
                self.llm_contadores["total"] += 1
                if status_llm in ("novos_dados", "sem_novos_dados",
                                  "intencao"):
                    self.llm_contadores["ok"] += 1
                    est["llm_falhas_seguidas"] = 0
                elif status_llm == "vazia":
                    self.llm_contadores["vazia"] += 1
                else:
                    self.llm_contadores["falha"] += 1
                    est["llm_falhas_seguidas"] = \
                        est.get("llm_falhas_seguidas", 0) + 1
                    if est["llm_falhas_seguidas"] >= 3:
                        est["pendencias"] = list(dict.fromkeys(
                            (est.get("pendencias") or []) + [
                                "interpretacao automatica instavel "
                                "(Luna) — validar dados com o cliente"]))
            try:
                est.setdefault("log_llm_shadow", []).append(registro)
            except Exception:
                # Falha de armazenamento também é auditada (contador +
                # tentativa de registro mínimo) — nunca silenciosa.
                self.llm_contadores["falha"] += 1
                try:
                    est["log_llm_shadow"] = [{
                        "em": agora.isoformat(), "mensagem": texto,
                        "status": "falha_armazenamento",
                        "detalhe": "log_llm_shadow nao gravavel"}]
                except Exception:
                    pass

        # V2.3.1 — complemento de ano ("de 2027" logo depois de
        # "dia 30/01"): completa/corrige o ano da data em discussão
        # usando o histórico/estado (parecer do marketing 12/12,
        # item 3A). Sem data em discussão, é insuficiente — não
        # inventa dia/mês.
        _m_ano = re.match(r"^\s*(?:de\s+)?(20\d{2})\s*[.!?]*$",
                          _normalizar(texto))
        if _m_ano and not info.get("data"):
            _ano = int(_m_ano.group(1))
            if est.get("data"):
                _d, _mes, _a = est["data"].split("/")
                if int(_a) != _ano:
                    info["data"] = "%s/%s/%04d" % (_d, _mes, _ano)
            elif (est.get("data_parcial") or {}).get("dia") \
                    and (est.get("data_parcial") or {}).get("mes"):
                info["data"] = "%02d/%02d/%04d" % (
                    est["data_parcial"]["dia"],
                    est["data_parcial"]["mes"], _ano)
                est["data_parcial"] = None

        # RENATA V2.2.3 + ajuste fino V2.3 — anáfora ("essa hora
        # mesmo", "isso mesmo", "é essa mesma"): só altera dado com
        # alvo correspondente e ainda pendente: pergunta única feita
        # no turno anterior, candidato do Maps, sugestão de data
        # parcial ou mensagem citada. Sem alvo (ou pergunta combinada
        # ambígua), não resolve nada do histórico automaticamente.
        _combinadas = est.get("perguntas_combinadas") or []
        _pergunta_recente = bool(est.get("ultima_pergunta")) and (
            est.get("ultima_pergunta_turno") is None
            or est.get("ultima_pergunta_turno") == est.get("turno", 0) - 1)
        _alvo_anafora = bool(
            citacao_texto or est.get("local_candidato")
            or (est.get("data_parcial") or {}).get("dia")
            or (_pergunta_recente and len(_combinadas) <= 1))
        if info.get("confirmacao_anaforica") and not _alvo_anafora:
            info.pop("confirmacao_anaforica", None)
        if info.get("confirmacao_anaforica") and est.get("ultima_pergunta") \
                and _alvo_anafora:
            campo_anafora = est["ultima_pergunta"]
            resolvido = _resolver_anafora(est, campo_anafora)
            if resolvido is not None:
                valor_anafora, aprox_anafora = resolvido
                # V2.2.4 — anáfora de local NUNCA resolve para a cidade
                # (teste 3: "Ipojuca" virou o local) nem para palavra sem
                # evidência de lugar ("aguardo", "isso").
                if campo_anafora == "local" and (
                        _normalizar(valor_anafora) ==
                        _normalizar(est.get("cidade") or "") or
                        _normalizar(valor_anafora).split()[0]
                        in _LOCAL_EXCLUSOES):
                    resolvido = None
            if resolvido is not None:
                valor_anafora, aprox_anafora = resolvido
                if info.get(campo_anafora) is None:
                    info[campo_anafora] = valor_anafora
                    if aprox_anafora:
                        info[campo_anafora + "_aproximado"] = True
                    est.setdefault("campo_origem", {})[campo_anafora] = "contexto"

        # RENATA V2.2.3 — reconhecimento pelado ("certo", "ok", "beleza"):
        # o cliente só está confirmando que entendeu, não respondendo à
        # pergunta pendente — a contagem do anti-loop NÃO avança (a pergunta
        # é refeita sem consumir uma tentativa). Sem isso, um "certo" após
        # um desvio de preço consumia a última tentativa e o fluxo
        # entregava a ficha sem a resposta que chegava na mensagem seguinte
        # (teste 1 ao vivo: "sera mais compacta mesmo" chegou depois do
        # handoff porque o "certo" tinha esgotado a formação).
        if re.search(r"^(certo|ok|beleza|entendi|tá bom|ta bom|tá|ta|blz|"
                     r"combinado|perfeito)\s*[.!?]*$",
                     _normalizar(texto)):
            _ultima = est.get("ultima_pergunta")
            if _ultima:
                _cont = (est.get("perguntas_repetidas") or {}).get(_ultima, 0)
                if _cont > 0:
                    est.setdefault("perguntas_repetidas", {})[_ultima] = \
                        _cont - 1

        # RENATA V2.2.2 — perfil de tom: detectado uma só vez (quando ainda
        # é None), a cada turno, a partir da mensagem e dos dados que ela
        # traz. Uma vez detectado, o perfil é mantido no atendimento.
        if est.get("perfil_tom") is None:
            est["perfil_tom"] = _detectar_perfil(texto, info)

        # V2.3.3+ — gênero do cliente p/ vocativo ("minha amiga" /
        # "meu amigo" / neutro): só com evidência, persistido no estado.
        _atualizar_genero(est, texto, info)

        # V2.3.1 — desistência é terminal para este atendimento: depois
        # da despedida, silêncio. Só volta se o cliente trouxer uma
        # NOVA intenção de contratação (novo evento), sem insistir.
        if est.get("desistencia_encerrada"):
            _nova_intencao = bool(
                info.get("tipo_evento") or info.get("ocasiao_informada")
                or info.get("intencao_contratacao_alta")
                or re.search(r"\b(quero|queria|preciso|voltei|"
                             r"mudei de ideia)\b.*\b(contratar|fechar|"
                             r"show|evento|banda)\b",
                             _normalizar(texto)))
            if not _nova_intencao:
                self.salvar()
                return {"acao": "suspenso_desistencia",
                        "mensagens": [], "estado": est}
            est["desistencia_encerrada"] = False
            est["followup_suspenso"] = False
            est["status"] = "03"
            est["etapa"] = 3

        # FRONTEIRA COM O ALEX (decisão do Adilson, 11/12/2026 ~02:12, com
        # correção do marketing 11/12/2026 ~02:13): depois que a Renata
        # passa a conversa para o Alex, HUMANO_ATIVO é TERMINAL para aquele
        # atendimento — ela fica em silêncio e a conversa passa a ser do
        # Alex. O bloqueio é PERSISTENTE (humano_ativo/encaminhado_alex
        # vivem no SQLite e sobrevivem a reinício). Única volta possível:
        # reengagement para um NOVO evento (_pode_reengajar, que consulta o
        # histórico/oportunidade anterior, não só a última mensagem).
        # Mensagem sobre negociação em andamento ou sobre o evento já
        # encaminhado NÃO reengaja: silêncio, mas a mensagem fica registrada
        # no histórico para o Alex ler.
        if est.get("humano_ativo") or est.get("encaminhado_alex"):
            if self._pode_reengajar(est, info, agora, texto,
                                    ultima_anterior):
                self._iniciar_reengagement(est, info, agora)
                # Cai no fluxo normal como novo ciclo (etapa 3, sem saudação).
            elif est.get("encaminhado_alex") and not est.get("humano_ativo") \
                    and _evento_contratado(est):
                # Evento CONTRATADO (status 08): UM único redirecionamento
                # ao Alex para QUALQUER mensagem do cliente (decisão do
                # Adilson, 11/12/2026 ~11:36) — depois, só silêncio. Antes
                # só temas de pós-fechamento redirecionavam; agora até um
                # "Oi" do cliente contratado recebe 1 recado. Com o evento
                # só encaminhado (status 05, negociação em andamento) não
                # há nem redirecionamento — silêncio total, porque o Alex
                # já está na conversa. Com humano_ativo (Alex já falando
                # no chat) também não há recado — silêncio (suspenso_humano).
                if not est.get("pos_fechamento_redirecionado"):
                    est["pos_fechamento_redirecionado"] = True
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["pós-fechamento — com o Alex"]))
                    self.salvar()
                    return {"acao": "encaminhar_pos_fechamento",
                            "mensagens": [MSG_POS_FECHAMENTO],
                            "estado": est}
                self.salvar()
                return {"acao": "suspenso_produtor", "mensagens": [],
                        "estado": est}
            else:
                self.salvar()
                acao = ("suspenso_humano" if est.get("humano_ativo")
                        else "suspenso_produtor")
                return {"acao": acao, "mensagens": [], "estado": est}
        elif est.get("status") == "08" and self._pode_reengajar(
                est, info, agora, texto, ultima_anterior):
            # Cliente já contratado que volta para um NOVO evento: o
            # reengagement tem prioridade sobre o redirecionamento.
            self._iniciar_reengagement(est, info, agora)
        elif _evento_contratado(est):
            # Evento contratado sem encaminhamento ativo (ex.: status 08
            # registrado pelo produtor): mesmo redirecionamento único,
            # para QUALQUER mensagem (decisão do Adilson, 11/12/2026
            # ~11:36). Checado DEPOIS do reengagement para um novo evento
            # não virar redirecionamento.
            if not est.get("pos_fechamento_redirecionado"):
                est["pos_fechamento_redirecionado"] = True
                est["pendencias"] = list(dict.fromkeys(
                    (est.get("pendencias") or []) +
                    ["pós-fechamento — com o Alex"]))
                self.salvar()
                return {"acao": "encaminhar_pos_fechamento",
                        "mensagens": [MSG_POS_FECHAMENTO], "estado": est}
            self.salvar()
            return {"acao": "suspenso_produtor", "mensagens": [],
                    "estado": est}

        # Cliente desiste -> encerrar e suspender follow-up.
        # V2.3.1 — desistência explícita interrompe a qualificação
        # (P0): uma despedida curta e respeitosa, sem alterar campos
        # (a extração já descartou os dados desta mensagem), sem nova
        # pergunta, sem vídeo, sem resumo. Depois, silêncio (status
        # 09 + follow-up suspenso; reengagement só p/ novo evento).
        if info.get("desiste"):
            est["status"] = "09"
            # Jornada comercial V2: motivo da perda só com evidência textual
            # de preço (conservador — sem evidência, "outro").
            est["motivo_perda"] = _motivo_perda_por_texto(texto)
            est["followup_suspenso"] = True
            est["desistencia_encerrada"] = True
            est["etapa"] = 99
            self._atualizar_oportunidade_ativa(est, status="cancelada")
            self.salvar()
            return {"acao": "encerrar_desistencia",
                    "mensagens": [MSG_DESISTENCIA],
                    "estado": est}

        # V2.3.1 — frustração sem desistência: oferece o humano UMA
        # vez e aguarda; se o cliente aceitar ("sim"), encaminha.
        # Reclamação não vira desistência automática nem insistência.
        if est.get("oferta_humano_pendente"):
            est["oferta_humano_pendente"] = False
            if re.search(r"^\s*(sim|pode|quero|isso|por favor|"
                         r"claro|manda|passa)\b",
                         _normalizar(texto)):
                info["pede_humano"] = True
        if info.get("frustracao") and not est.get("frustracao_oferecida") \
                and not any(info.get(c) for c in (
                    "data", "horario", "duracao", "local", "cidade",
                    "bairro", "tipo_evento", "estilos", "integrantes",
                    "formacao_preferencia", "publico")):
            est["frustracao_oferecida"] = True
            est["oferta_humano_pendente"] = True
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["cliente frustrado — oferecido atendimento humano"]))
            self.salvar()
            return {"acao": "oferecer_humano",
                    "mensagens": [MSG_FRUSTRACAO_OFERECE_HUMANO],
                    "estado": est}

        # Pede atendimento humano -> suspender automação e encaminhar.
        if info.get("pede_humano"):
            est["humano_ativo"] = True
            est["status"] = "02"
            self.salvar()
            return {"acao": "encaminhar_humano", "mensagens": [MSG_HUMANO],
                    "estado": est}

        # Mensagem pessoal ao Adilson (não comercial) -> não interferir.
        if self._eh_pessoal(texto):
            return {"acao": "ignorar_pessoal", "mensagens": [], "estado": est}

        # Pede informações confidenciais (custos internos) -> não fornecer.
        if info.get("pede_info_confidencial"):
            self.salvar()
            return {"acao": "recusar_confidencial", "mensagens": [MSG_CONFIDENCIAL],
                    "estado": est}

        # Pede desconto -> encaminhar ao produtor (sem negociar).
        if info.get("pede_desconto"):
            est["observacoes"] = (est.get("observacoes") or "") + \
                " Cliente pediu desconto — encaminhar ao produtor."
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) + ["negociação de desconto (produtor)"]))
            self.salvar()
            return {"acao": "encaminhar_desconto_produtor",
                    "mensagens": [msg_desconto(est)], "estado": est}

        # RENATA V2 — confirmação de contratação ("tá fechado!"): a Renata
        # NUNCA confirma contratação (sem contrato/sinal). Encaminha ao
        # produtor e registra a pendência; o fluxo continua normalmente.
        if info.get("confirma_contratacao"):
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["contratação aguardando contrato/sinal (produtor)"]))
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Cliente disse que fechou — aguardando contrato/sinal "
                "(produtor).").strip()
            self.salvar()
            return {"acao": "aguardar_contrato",
                    "mensagens": [MSG_AGUARDANDO_CONTRATO], "estado": est}

        # RENATA V2 — pergunta de preço insistente (2+ vezes): reconhecer a
        # intenção, explicar a personalização (MSG_CONFIDENCIAL, sem valores)
        # e encaminhar ao produtor com a observação. O fluxo continua no
        # mesmo turno (não se perde dado informado junto).
        pergunta_preco = info.get("pergunta_preco")
        msg_preco_repetido = False
        if pergunta_preco:
            est["perguntas_preco"] = est.get("perguntas_preco", 0) + 1
            if est["perguntas_preco"] >= 2 and not est.get("preco_encaminhado"):
                est["preco_encaminhado"] = True
                msg_preco_repetido = True
                est["pendencias"] = list(dict.fromkeys(
                    (est.get("pendencias") or []) +
                    ["preço perguntado 2+ vezes — encaminhar ao produtor"]))
                est["observacoes"] = ((est.get("observacoes") or "") +
                    " Cliente perguntou o preço %d vezes — encaminhar ao "
                    "produtor." % est["perguntas_preco"]).strip()

        # Ajuste fino V2.3 — divergência de data Luna × complemento:
        # esclarecer com o cliente antes de consultar a agenda. A
        # resposta pode ser a data explícita ou "a primeira/segunda"
        # (ordem apresentada na pergunta de esclarecimento).
        if est.get("data_divergente") and not info.get("data_divergente"):
            _div = est["data_divergente"]
            _candidatas = [_div.get("luna"), _div.get("complemento")]
            if not info.get("data"):
                if re.search(r"\bprimeira\b", _normalizar(texto)):
                    info["data"] = _candidatas[0]
                elif re.search(r"\bsegunda\b", _normalizar(texto)):
                    info["data"] = _candidatas[1]
            if info.get("data"):
                est["data_divergente"] = None
                est["pendencias"] = [
                    p for p in (est.get("pendencias") or [])
                    if "data divergente" not in p]
        if info.get("data_divergente"):
            est["data_divergente"] = info["data_divergente"]
            est["data"] = None
            est["situacao_agenda"] = None
            est["conflito"] = None
            est["agenda_preliminar"] = None
            est["agenda_intervalo"] = None
            est["agenda_deferida"] = False
            est["etapa"] = min(est.get("etapa", 3), 3)
            est["ultima_pergunta"] = "data"
            est["ultima_pergunta_turno"] = est.get("turno", 0)
            est["perguntas_combinadas"] = ["data"]
            _set_campo_estado(est, "data", "AGUARDANDO_CONFIRMACAO")
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["data divergente — esclarecer com o cliente"]))
        # RENATA V2 — modelo por intenção: novo evento (data E tipo
        # diferentes da oportunidade ativa) abre uma nova oportunidade sem
        # apagar a anterior; correção do mesmo evento atualiza e revalida
        # os dependentes (data → reconsultar agenda; público/ambiente/som/
        # formação/tipo → reavaliar som).
        # RENATA V2.2 — msg_correcao: confirmação calorosa quando o cliente
        # corrige um dado já coletado ("Ahh, certo! 100 pessoas então 😊").
        msg_correcao = None
        mudancas = []
        if self._detectar_novo_evento(est, info):
            self._criar_nova_oportunidade(est, info)
        else:
            if info.get("data") and est.get("data") \
                    and info["data"] != est["data"]:
                mudancas.append("data de %s para %s" % (est["data"], info["data"]))
                est["situacao_agenda"] = None
                est["conflito"] = None
                # V2.2.3 — data mudou: os dois momentos da Agenda perdem a
                # validade (a nova data é consultada no próximo passo da
                # etapa 4, com a regra de intenção vigente).
                est["agenda_preliminar"] = None
                est["agenda_intervalo"] = None
                # RENATA V2.1 — data mudou: o adiamento da consulta perde a
                # validade (a nova data é consultada no próximo passo da
                # etapa 4, com a regra de intenção vigente).
                est["agenda_deferida"] = False
                est["pendencias"] = [p for p in (est.get("pendencias") or [])
                                     if "conflito de data" not in p]
                est["etapa"] = min(est.get("etapa", 3), 4)
            reavaliar_som = False
            for campo, rotulo in (("publico", "público"),
                                  ("ambiente", "ambiente"),
                                  ("som_no_local", "som no local"),
                                  ("integrantes", "formação"),
                                  ("tipo_evento", "tipo de evento")):
                if info.get(campo) is not None and est.get(campo) is not None \
                        and info[campo] != est[campo]:
                    mudancas.append("%s de %s para %s" % (
                        rotulo, est[campo], info[campo]))
                    reavaliar_som = True
            if reavaliar_som and est.get("avaliacao_som") is not None:
                est["avaliacao_som"] = None
                est["som_mensagem_enviada"] = False
                est["etapa"] = min(est.get("etapa", 3), 9)
            if mudancas:
                est["observacoes"] = ((est.get("observacoes") or "") +
                    " Cliente mudou: %s — dependentes revalidados."
                    % "; ".join(mudancas)).strip()
                # RENATA V2.2 — humanização: reconhecer a correção com
                # naturalidade, confirmando o novo valor (exemplo do
                # marketing: "Ahh, certo! 100 pessoas então 😊").
                msg_correcao = _msg_correcao(mudancas, est)

        # V2.3.4 P0 — conflito início/término/duração (caso Maycon):
        # intervalo informado (22h–23h) + duração incompatível depois
        # (1h30) NÃO troca o término em silêncio: confirma antes.
        # Regra geral: correção explícita substitui; complementar
        # acrescenta; contraditória esclarece; ambígua fica pendente.
        _correcao_explicita = bool(re.search(
            r"na verdade|não é|nao é|corrigindo|mudei|troquei|mudou|"
            r"agora é|o certo é|quero mudar|pode mudar|melhor",
            _normalizar(texto))) or bool(info.get("correcao_explicita"))
        if est.get("conflito_tempo"):
            _conf = est["conflito_tempo"]
            if info.get("intervalo_informado"):
                est["conflito_tempo"] = None  # novo intervalo substitui
            elif _afirmacao_curta(texto) or re.search(
                    r"^\s*(sim|pode|isso|esse|confirmo|beleza|ok)\b",
                    _normalizar(texto)):
                est["duracao"] = _conf["duracao_proposta"]
                est["termino_informado"] = _conf["termino_proposto"]
                _set_campo_estado(est, "duracao", "CONFIRMADO")
                est["conflito_tempo"] = None
                est["agenda_intervalo"] = None  # reconsulta intervalo
                info.pop("duracao", None)
            elif re.search(r"^\s*(não|nao|negativo|mantém|mantem)\b",
                           _normalizar(texto)):
                est["conflito_tempo"] = None
                info.pop("duracao", None)
            elif info.get("duracao") and not _correcao_explicita:
                # Outra duração sem resolver: mantém a pergunta.
                info.pop("duracao", None)
                self.salvar()
                return {"acao": "confirmar_conflito_tempo",
                        "mensagens": [_conf["pergunta"]],
                        "estado": est}
        if (info.get("duracao") and not info.get("intervalo_informado")
                and not _correcao_explicita
                and est.get("termino_informado") and est.get("horario")
                and est.get("duracao")
                and _duracao_horas(info["duracao"])
                and abs(_duracao_horas(info["duracao"])
                        - _duracao_horas(est["duracao"])) > 0.01):
            _ini = est["horario"]
            _h, _m = (int(x) for x in _ini.split(":"))
            _total = _h * 60 + _m + int(round(
                _duracao_horas(info["duracao"]) * 60))
            _termino_prop = "%02d:%02d" % ((_total // 60) % 24,
                                           _total % 60)
            _pergunta = (
                "Perfeito! 😊 Só pra confirmar contigo: tu tinha me "
                "falado das %s às %s. Com %s de show, ficaria das %s "
                "às %s mesmo?" % (
                    _formatar_hora_curta(_ini),
                    _formatar_hora_curta(est["termino_informado"]),
                    _duracao_texto(info["duracao"]),
                    _formatar_hora_curta(_ini),
                    _formatar_hora_curta(_termino_prop)))
            est["conflito_tempo"] = {
                "duracao_proposta": info["duracao"],
                "termino_proposto": _termino_prop,
                "pergunta": _pergunta}
            est["ultima_pergunta"] = "conflito_tempo"
            est["ultima_pergunta_turno"] = est.get("turno", 0)
            # Dado complementar do mesmo turno não se perde.
            if info.get("estilos"):
                est["estilos"] = list(dict.fromkeys(
                    est["estilos"] + info["estilos"]))
            if info.get("formacao_preferencia"):
                est["formacao_preferencia"] = info["formacao_preferencia"]
            if info.get("tipo_evento") and not est.get("tipo_evento"):
                est["tipo_evento"] = info["tipo_evento"]
            self.salvar()
            return {"acao": "confirmar_conflito_tempo",
                    "mensagens": [_pergunta], "estado": est}

        # V2.2.5 — foto dos campos ANTES deste turno (guarda de pergunta
        # adiada, Bug 6): o diff depois do loop diz o que ESTE turno
        # preencheu/alterou.
        campos_antes = {f: est.get(f) for f in EVENT_FIELDS
                        if f in ("data", "tipo_evento", "cidade", "bairro",
                                 "local", "horario", "duracao",
                                 "som_no_local", "ambiente", "publico",
                                 "estilos", "integrantes",
                                 "formacao_preferencia", "local_regiao",
                                 "ocasiao_informada", "categoria_comercial",
                                 "ambiente_tipo", "data_indefinida")}
        # Atualiza os campos com o que foi informado (sem sobrescrever o que
        # já existe com vazio).
        for campo in ("nome", "data", "cidade", "bairro", "local", "endereco",
                      "horario", "duracao", "tipo_evento", "som_no_local",
                      "ambiente", "publico", "integrantes",
                      # V2.2.4 — preferência de formação e região do local.
                      "formacao_preferencia", "local_regiao",
                      "formacao_preferencia_solicitada",
                      # V2.2.5 — ocasião em texto livre e tipo de espaço.
                      "ocasiao_informada", "categoria_comercial",
                      "ambiente_tipo",
                      # V2.3.4 — referência geográfica e término
                      # informado (intervalo dito pelo cliente).
                      "ponto_referencia", "termino_informado"):
            if info.get(campo) is not None:
                valor = info[campo]
                # RENATA V2.3 — tabela de estados do Maps: endereço
                # CONFIRMADO não reabre por resposta de cidade solta;
                # só correção explícita do cliente reabre a busca.
                if campo == "cidade" and est.get("local_validado") \
                        and est.get("cidade") and valor != est["cidade"] \
                        and not re.search(
                            r"na verdade|não é|nao é|corrigindo|errado|"
                            r"mudei|troquei|agora é|passou a ser|"
                            r"o certo é", _normalizar(texto)):
                    est["observacoes"] = (
                        (est.get("observacoes") or "") +
                        " Cidade citada (%s) difere da confirmada (%s) "
                        "sem correção explícita — mantido o endereço "
                        "confirmado." % (valor, est["cidade"])).strip()
                    continue
                # V2.3.1 — local CONFIRMADO (Maps) não é sobrescrito
                # por nome solto sem correção explícita do cliente
                # (anti-contaminação): frase qualquer não troca o
                # estabelecimento já validado.
                if campo == "local" and est.get("local_validado") \
                        and est.get("local") and valor != est["local"] \
                        and not re.search(
                            r"na verdade|não é|nao é|corrigindo|errado|"
                            r"mudei|troquei|agora é|passou a ser|"
                            r"o certo é|mudou|vai ser (no|na|em)",
                            _normalizar(texto)):
                    est["observacoes"] = (
                        (est.get("observacoes") or "") +
                        " Local citado (%s) difere do confirmado (%s) "
                        "sem correção explícita — mantido o confirmado."
                        % (valor, est["local"])).strip()
                    continue
                # RENATA V2.1 — repetição abreviada do mesmo local ("na
                # balrom" depois de "balrom recepcoes"): é o MESMO local —
                # mantém a forma mais completa, sem sobrescrever.
                if campo == "local" and est.get("local"):
                    atual = est["local"]
                    if atual.lower().startswith(valor.lower()) \
                            or valor.lower().startswith(atual.lower()):
                        valor = (atual if len(atual) >= len(valor)
                                 else valor)
                # V2.2.3 — o cliente mudou o local: a busca do Maps e a
                # validação anteriores não valem para o novo nome.
                # V2.2.4 — correção de local OU de cidade invalida TUDO
                # que veio do Maps (bairro, endereço, confirmação) e
                # volta a etapa para 5 (nova busca com a cidade corrigida
                # como referência). Teste 1 ao vivo: a correção "é na
                # balrom aqui mesm em recife" não invalidou o Rio.
                if campo in ("local", "cidade") and est.get(campo) \
                        and est[campo] != valor \
                        and (est.get("local_validado")
                             or (est.get("campo_origem") or {}).get(campo) == "maps"
                             or (est.get("campo_origem") or {}).get("local") == "maps"):
                    _invalidar_localizacao_maps(est, info)
                    est["etapa"] = min(est.get("etapa", 5), 5)
                elif campo == "local" and est.get("local") \
                        and est["local"] != valor:
                    est["local_busca_feita"] = False
                    est["local_validado"] = False
                    # V2.2.4 — local novo (mesmo sem origem Maps) precisa
                    # de busca no Maps: volta a etapa para 5. Sem isso, o
                    # novo nome ficava sem validação (teste 2 ao vivo:
                    # "Pub Pizza" nunca foi buscado depois de "Camaragibe"
                    # ter virado local por engano).
                    est["etapa"] = min(est.get("etapa", 5), 5)
                elif campo == "local" and not est.get("local") \
                        and est.get("etapa", 5) > 5:
                    # V2.2.4 — primeiro local informado DEPOIS da etapa 5
                    # (o cliente disse a cidade primeiro e o espaço
                    # depois, teste 2 ao vivo): volta para 5 para buscar
                    # e validar o local no Maps.
                    est["etapa"] = 5
                est[campo] = valor
                # V2.3.4 decisão D (caso Samuel): bairro/cidade novo
                # após busca inconclusiva dispara NOVA pesquisa com os
                # dados consolidados (antes: local_busca_feita travava
                # e o bairro nunca era usado). Limite em _buscar.
                if campo in ("bairro", "cidade") \
                        and campos_antes.get(campo) != valor \
                        and est.get("local") \
                        and not est.get("local_validado") \
                        and est.get("local_busca_feita") \
                        and not est.get("local_candidato") \
                        and not est.get("encaminhado_alex"):
                    est["local_busca_feita"] = False
                    if est.get("etapa", 5) > 5:
                        est["etapa"] = 5
                # V2.2.3 — origem do valor (rastreabilidade da ficha).
                if campo not in (est.get("campo_origem") or {}):
                    est.setdefault("campo_origem", {})[campo] = "mensagem"
                # RENATA V2.1 — campo informado: estado CONFIRMADO (ou
                # APROXIMADO quando o valor é estimado) e zera o contador
                # do anti-loop (a pergunta foi respondida).
                # V2.2.3 — estados vindos da interpretação contextual
                # (AGUARDANDO_CONFIRMACAO etc.) têm prioridade.
                estado_override = (info.get("campo_estados") or {}).get(campo)
                if estado_override:
                    _set_campo_estado(est, campo, estado_override)
                elif info.get(campo + "_aproximado"):
                    _set_campo_estado(est, campo, "APROXIMADO")
                else:
                    _set_campo_estado(est, campo, "CONFIRMADO")
                # V2.2.3 — o campo foi preenchido (ou corrigido): pendências
                # e observações derivadas do valor antigo não valem mais.
                _limpar_pendencias_campo(est, campo)
                _invalidar_derivados(est, campo)
                if campo == "publico":
                    est["publico_maximo"] = bool(info.get("publico_maximo"))
                if campo == "local" and info.get("local_texto_original"):
                    est["local_texto_original"] = info["local_texto_original"]
                est.setdefault("perguntas_repetidas", {})[campo] = 0
                if campo in ("cidade", "bairro", "local_regiao"):
                    est["perguntas_repetidas"]["cidade_bairro"] = 0
                # RENATA V2.2.2 — o campo perguntado foi respondido: a
                # pergunta não vale mais para a próxima mensagem.
                if est.get("ultima_pergunta") == campo:
                    est["ultima_pergunta"] = None
        # Ajuste fino V2.3 — preferência/intenção/dúvida registradas
        # sem confirmar formação, valor, disponibilidade ou contrato.
        msg_preferencia = None
        if info.get("formacao_fora_do_padrao"):
            if not est.get("formacao_fora_do_padrao"):
                msg_preferencia = MSG_FORMACAO_FORA_PADRAO
            est["formacao_fora_do_padrao"] = True
            est["formacao_requer_alinhamento_alex"] = True
            est["formacao_pendente_validacao"] = True
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["formação fora do padrão (%s) — alinhar com Alex"
                 % (est.get("formacao_preferencia_solicitada")
                    or "preferência solicitada")]))
        if info.get("preferencia_economica"):
            if not est.get("preferencia_economica") \
                    and not msg_preferencia:
                msg_preferencia = MSG_PREFERENCIA_ECONOMICA
            est["preferencia_economica"] = True
            est["formacao_requer_alinhamento_alex"] = True
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["preferência econômica — alinhar formação/valor "
                 "com Alex"]))
        if info.get("pergunta_som"):
            est["pergunta_som"] = True
        if info.get("intencao_contratacao_alta"):
            est["intencao_contratacao_alta"] = True
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["intenção de contratação alta — Alex alinhar contrato"]))
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Cliente demonstrou intenção alta de fechar — "
                "contratação NÃO confirmada pela Renata.").strip()
        if info.get("data_indefinida"):
            est["data_indefinida"] = True
        if info.get("em_casa"):
            est["em_casa"] = True
        # V2.2.4 — data PARCIAL (dia sem mês): reconhece a parte recebida
        # e pergunta só o que falta; quando dia + mês se juntam, vira
        # data definitiva (com rolagem para o próximo ano se já passou).
        if info.get("data_parcial"):
            # V2.3.2 — correção de componente: cliente corrige o DIA de
            # uma data já consolidada ("na verdade dia 21"): a data e a
            # consulta anterior da agenda perdem a validade; o dia novo
            # fica parcial (mês a confirmar, sugerido = mês anterior).
            _dia_novo = info["data_parcial"].get("dia")
            if est.get("data") and _dia_novo \
                    and _dia_novo != int(est["data"][:2]) \
                    and re.search(r"na verdade|não é|nao é|corrigindo|"
                                  r"mudei|troquei|mudou|agora é|"
                                  r"o certo é", _normalizar(texto)):
                _mes_antigo = int(est["data"][3:5])
                est["data"] = None
                est["situacao_agenda"] = None
                est["conflito"] = None
                est["agenda_preliminar"] = None
                est["agenda_intervalo"] = None
                est["agenda_deferida"] = False
                est["pendencias"] = [p for p in (est.get("pendencias") or [])
                                     if "conflito de data" not in p]
                est["etapa"] = min(est.get("etapa", 3), 3)
                info["data_parcial"].setdefault("mes_sugerido", _mes_antigo)
            parcial = dict(est.get("data_parcial") or {})
            parcial.update(info["data_parcial"])
            parcial.setdefault("mes_sugerido", agora.month)
            if parcial.get("dia") and parcial.get("mes"):
                try:
                    d = datetime(agora.year, parcial["mes"], parcial["dia"])
                    if d < agora:
                        d = datetime(agora.year + 1, parcial["mes"],
                                    parcial["dia"])
                    est["data"] = d.strftime("%d/%m/%Y")
                    est["data_parcial"] = None
                    _set_campo_estado(est, "data", "CONFIRMADO")
                    est.setdefault("perguntas_repetidas", {})["data"] = 0
                    _limpar_pendencias_campo(est, "data")
                    if est.get("etapa", 3) > 4 \
                            and est.get("situacao_agenda") is None:
                        est["agenda_deferida"] = True
                except ValueError:
                    est["data_parcial"] = parcial
            else:
                est["data_parcial"] = parcial
                _set_campo_estado(est, "data", "PARCIAL")
        # V2.2.4 — confirmação do mês sugerido: "sim"/"isso mesmo" como
        # resposta à pergunta da data parcial ("Dia 14 agora de dezembro
        # mesmo?") confirma o mês corrente.
        # V2.3.2 — as formas reais "isso" e "sim sim" (12/12/2026) não
        # casavam com a lista antiga e a data nunca consolidava (resumo
        # "mês a confirmar" após confirmação). Agora: afirmação curta +
        # dia parcial pendente + pergunta de data recente (sozinha ou
        # na combinada) consolida dia+mês+ano. Candidato do Maps
        # pendente tem prioridade (a afirmação é dele, não do mês).
        _combinadas_data = est.get("perguntas_combinadas") or []
        if (not est.get("data") and (est.get("data_parcial") or {}).get("dia")
                and not (est.get("data_parcial") or {}).get("mes")
                and not est.get("local_candidato")
                and (est.get("ultima_pergunta") == "data"
                     or "data" in _combinadas_data
                     or (est.get("data_mes_perguntado_turno") is not None
                         and est["data_mes_perguntado_turno"]
                         >= est.get("turno", 0) - 2
                         and est.get("ultima_pergunta") in (
                             "horario", "duracao", "local",
                             "cidade_bairro", None)))
                and _afirmacao_curta(texto)):
            dia = est["data_parcial"]["dia"]
            mes = (est["data_parcial"].get("mes_sugerido")
                   or agora.month)
            try:
                ano = agora.year + (1 if mes < agora.month else 0)
                d = datetime(ano, mes, dia)
                if d.date() < agora.date() and mes == agora.month:
                    # Dia já passou neste mês e o cliente confirmou o
                    # mês corrente: mantém o mês confirmado no próximo
                    # ano só se não houver leitura melhor — nunca
                    # inventa outro mês sem o cliente dizer.
                    d = datetime(ano + 1, mes, dia)
                est["data"] = d.strftime("%d/%m/%Y")
                est["data_parcial"] = None
                _set_campo_estado(est, "data", "CONFIRMADO")
                est.setdefault("perguntas_repetidas", {})["data"] = 0
                _limpar_pendencias_campo(est, "data")
                if est.get("ultima_pergunta") == "data":
                    est["ultima_pergunta"] = None
                # Agenda só após consolidar (parecer 12/12): se a etapa
                # da agenda já passou, a consulta deferida roda na
                # etapa 9 / antes do resumo, com a data completa.
                if est.get("etapa", 3) > 4 \
                        and est.get("situacao_agenda") is None:
                    est["agenda_deferida"] = True
            except ValueError:
                pass
        # V2.2.4 — período do dia: registrado da menção explícita; um
        # horário concreto no mesmo turno (ou depois) substitui o período
        # — o resumo NUNCA mostra "período da tarde" e "20h" juntos.
        if info.get("periodo"):
            est["periodo"] = info["periodo"]
        if info.get("horario"):
            est["periodo"] = None
        # V2.2.3 — esclarecimento residência × estabelecimento: a Renata
        # perguntou onde o show acontece; a resposta decide.
        if est.get("local_tipo") == "a_confirmar":
            if info.get("em_casa"):
                est["local_tipo"] = "residencia"
                est["local"] = None
                est["local_validado"] = False
                _limpar_pendencias_campo(est, "local")
                est["pendencias"] = [
                    p for p in (est.get("pendencias") or [])
                    if "residência ou no estabelecimento" not in p]
            elif info.get("local"):
                est["local_tipo"] = "estabelecimento"
                est["pendencias"] = [
                    p for p in (est.get("pendencias") or [])
                    if "residência ou no estabelecimento" not in p]
        if info.get("som_solicitado") and not est.get("som_solicitado"):
            est["som_solicitado"] = True
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Cliente pediu que a banda leve a estrutura de som.").strip()
        if info.get("publico_indefinido") and est.get("publico") is None:
            _set_campo_estado(est, "publico", "INDEFINIDO_PELO_CLIENTE")
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["público estimado — aguardando definição (produtor)"]))
        if info.get("ja_conhece") is not None:
            est["ja_conhece"] = info["ja_conhece"]
        # V2.3.4 decisões A/B: pendência de material específico SÓ
        # com solicitação explícita; Instagram condicional.
        if info.get("pedido_video_explicito"):
            est["pedido_video_explicito"] = info["pedido_video_explicito"]
            _rot = (info["pedido_video_explicito"]
                    if isinstance(info["pedido_video_explicito"], str)
                    else "material do show")
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["cliente pediu vídeo/registro de %s — Alex enviar "
                 "referência (produtor)" % _rot]))
        if info.get("pedido_mais_videos"):
            est["pedido_mais_videos"] = True
        if info.get("estilos"):
            est["estilos"] = list(dict.fromkeys(est["estilos"] + info["estilos"]))
            _set_campo_estado(est, "estilos", "CONFIRMADO")
            est.setdefault("perguntas_repetidas", {})["estilos"] = 0
            # V2.2.5 (item 07): estilos informados depois da pendência —
            # a pendência "aguardando definição" não pode ficar na ficha
            # quando o dado já está validado no estado.
            _limpar_pendencias_campo(est, "estilos")
        if info.get("instrumentos_adicionais"):
            est["instrumentos_adicionais"] = list(dict.fromkeys(
                est["instrumentos_adicionais"] + info["instrumentos_adicionais"]))
            _set_campo_estado(est, "integrantes", "CONFIRMADO")
            est.setdefault("perguntas_repetidas", {})["integrantes"] = 0
        # RENATA V2.1 — "não sei" sobre um campo: marca INDEFINIDO_PELO_
        # CLIENTE (não trava) e registra a pendência na ficha.
        # V2.2.3 — "ainda não sei" marca A_DEFINIR (o cliente vai definir
        # depois), com pendência própria.
        for campo in info.get("indefinido") or []:
            # Só marca indefinido quando o campo continua sem valor (se a
            # mensagem trouxe o dado junto, o dado vale).
            if est.get(campo) in (None, [], ""):
                rotulo = ROTULOS_CAMPO.get(campo, campo)
                if campo in (info.get("a_definir") or []):
                    _set_campo_estado(est, campo, "A_DEFINIR")
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["%s — a definir (produtor)" % rotulo]))
                else:
                    _set_campo_estado(est, campo, "INDEFINIDO_PELO_CLIENTE")
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["%s indefinido pelo cliente" % rotulo]))
                est.setdefault("perguntas_repetidas", {})[campo] = 0
                # RENATA V2.2.2 — "não sei" também responde à pergunta.
                if est.get("ultima_pergunta") == campo:
                    est["ultima_pergunta"] = None
                if campo == "data":
                    est["data_indefinida"] = True
        # RENATA V2.1 — o endereço completo foi perguntado (uma só vez, na
        # etapa 5) e o cliente seguiu sem responder: vira pendência para a
        # ficha, sem travar o fluxo. (A etapa 5 não é revisitada depois de
        # avançar, por isso a marcação acontece aqui, no processamento da
        # mensagem seguinte — depois de extrair o endereço, se houver.)
        if est.get("endereco_perguntado") and not est.get("endereco") \
                and _estado_campo(est, "endereco") == "NAO_INFORMADO":
            self._marcar_pendente_humano(est, "endereco")
        # RENATA V2.1 — tipo ambíguo: informação PARCIAL, o fluxo pergunta
        # explicitamente a ocasião (etapa 8).
        if info.get("tipo_ambiguo"):
            _set_campo_estado(est, "tipo_evento", "PARCIAL")
        # RENATA V2.1 — referência ao histórico ("o mesmo do ano passado"):
        # marca a flag; NUNCA inventa os dados do evento anterior.
        if info.get("referencia_historico"):
            est["referencia_historico"] = True
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Cliente referenciou o evento do ano passado — consultar "
                "o histórico; não inventar dados.").strip()

        # RENATA V2 — natureza ambígua do evento: registra e deixa o fluxo
        # perguntar explicitamente (MSG_TIPO, etapa 8).
        if info.get("tipo_ambiguo"):
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["tipo de evento ambíguo — confirmar ocasião"]))
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Cliente mencionou dois tipos possíveis (%s) — confirmar "
                "a ocasião." % ", ".join(info.get("tipos_possiveis") or [])).strip()

        # RENATA V2 — travas comerciais (sem inventar valores, sem bloquear
        # o fluxo: registrar pendência e seguir a qualificação).
        if info.get("duracao_acima"):
            # V2.2.3 — invalida a exceção anterior antes de registrar a
            # nova (só a última vale; a correção para duração normal limpa
            # tudo em _invalidar_derivados, no loop de campos).
            _invalidar_derivados(est, "duracao")
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["duração acima de 3h (%s) — encaminhar exceção ao Alex"
                 % info["duracao_acima"]]))
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Cliente pediu %s de show (acima de 3h) — não confirmado."
                % info["duracao_acima"]).strip()
        # V2.2.5 — duração fora do padrão COM erro de digitação ("5
        # goras"): o cliente pediu 5 horas — exceção para o Alex, nunca
        # transformada em opção permitida (item 08).
        if info.get("duracao_fora_do_padrao"):
            _invalidar_derivados(est, "duracao")
            # V2.2.5 — a exceção fica registrada no estado (não só na
            # pendência): o Alex vê o que foi pedido e a ficha/auditoria
            # não perdem o valor.
            est["duracao_fora_do_padrao"] = info["duracao_fora_do_padrao"]
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["duração acima de 3h (%s) — encaminhar exceção ao Alex"
                 % info["duracao_fora_do_padrao"]]))
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Cliente pediu %s de show (acima de 3h) — não confirmado."
                % info["duracao_fora_do_padrao"]).strip()
        if est.get("integrantes") and est["integrantes"] < 3:
            est["formacao_pendente_validacao"] = True
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["formação abaixo do trio — validar com produtor"]))
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Formação de %d integrante(s) (abaixo do trio) — validar "
                "com produtor; formação não confirmada."
                % est["integrantes"]).strip()

        # RENATA V2.1 — confirmação de local (lugares.py): se a Renata
        # sugeriu um local e o cliente respondeu, a resposta decide — 'sim'
        # preenche cidade/bairro/endereço do candidato; 'nao' descarta e a
        # etapa 5 pergunta cidade/bairro; qualquer outra coisa é dado novo
        # (extrair() já rodou) e a confirmação NÃO se repete.
        # V2.2.5 — campos que ESTE turno preencheu/alterou (guarda de
        # pergunta adiada, Bug 6 — ver _pergunta_adiada): o diff entre a
        # foto de antes do loop e o estado agora. Inclui data parcial,
        # estilos e demais blocos acima (a foto foi tirada antes do loop
        # e o diff é calculado aqui, antes do handler de confirmação —
        # os dados do Maps copiados pelo "sim" NÃO são do turno).
        est["campos_turno"] = [f for f in campos_antes
                               if est.get(f) != campos_antes.get(f)]
        # RENATA V2.3 — progresso fora da pergunta não consome o
        # anti-loop: se o cliente informou OUTRO campo (ex.: som/
        # ambiente espontâneos enquanto a pergunta era estilos), a
        # conversa avançou — a pergunta pendente ganha fôlego em vez
        # de virar pendência humana e encerrar a qualificação cedo.
        _ultima = est.get("ultima_pergunta")
        if _ultima and est["campos_turno"] \
                and _ultima not in est["campos_turno"] \
                and set(est["campos_turno"]) & {
                    "som_no_local", "ambiente", "publico",
                    "ambiente_tipo"}:
            _pr = est.setdefault("perguntas_repetidas", {})
            if _pr.get(_ultima, 0) > 0:
                _pr[_ultima] -= 1
        # V2.2.4 — (a) guarda de geração: uma confirmação só vale para o
        # candidato da busca MAIS RECENTE (resposta atrasada nunca
        # sobrescreve dados de uma pesquisa mais recente); (b) REGIÃO: se
        # o candidato é uma região (ex.: "Praia de Muro Alto"), o "sim"
        # registra a região + endereço e o local fica a confirmar (o
        # estabelecimento dentro da região); (c) CIDADE: se o candidato é
        # só a cidade, rejeita (cidade não é estabelecimento).
        if est.get("local_candidato") is not None:
            cand = est["local_candidato"]
            # V2.2.5 — interpretar ANTES de descartar (Bug 1): na V2.2.4 o
            # candidato era apagado antes da interpretação; com resp=None
            # ("esse mesmo!" não reconhecido) o Di Branco confirmado se
            # perdia e cada mensagem seguinte gerava uma busca nova.
            resp = self._interpretar_confirmacao_local(texto)
            if info.get("confirmacao_citacao"):
                resp = "sim"
            geracao_ok = (cand.get("_geracao") is None
                          or cand.get("_geracao")
                          == est.get("local_busca_geracao", 0))
            if not geracao_ok:
                # Candidato de uma busca superada: descarta sem perguntar
                # de novo — a etapa 5 resolve com o local atual.
                est["local_candidato"] = None
                resp = None
            if resp in ("sim", "nao"):
                # Confirmação ou rejeição decidida: o candidato sai da
                # mesa (os ramos abaixo aplicam o resultado).
                est["local_candidato"] = None
                # V2.3.2 — a afirmação deste turno resolveu o local:
                # o fluxo segue para a próxima pergunta (não silencia).
                est["_confirmou_local_turno"] = est.get("turno", 0)
            if resp == "sim" and _normalizar(cand.get("nome", "")) == \
                    _normalizar(est.get("cidade") or ""):
                # O candidato É a cidade: rejeita como estabelecimento.
                resp = "nao"
                est["local"] = None
                est["pendencias"] = list(dict.fromkeys(
                    (est.get("pendencias") or []) +
                    ["estabelecimento — confirmar o espaço do evento "
                     "(produtor)"]))
            if resp == "sim" and est.get("cidade") and (
                    (cand.get("cidade")
                     and _norm_geo(cand["cidade"])
                     != _norm_geo(est["cidade"])
                     and _norm_geo(cand["cidade"])
                     not in _norm_geo(est["cidade"])
                     and _norm_geo(est["cidade"])
                     not in _norm_geo(cand["cidade"]))
                    # Ressalva 12/12/2026: UF divergente também é
                    # divergência grosseira, mesmo com cidade homônima
                    # ou candidato sem cidade ("Santa Cruz" RN).
                    or ((cand.get("uf") or "").upper()
                        and (cand.get("uf") or "").upper()
                        != (est.get("uf") or "PE").upper())):
                # V2.3.2 — verificação 4 (antes de gravar): candidato
                # geograficamente incompatível com a cidade informada
                # nunca é gravado, mesmo com "sim" (o cliente pode ter
                # confirmado sem perceber o estado). Endereço pendente
                # pro Alex é melhor que endereço errado.
                resp = "nao"
                est["pendencias"] = list(dict.fromkeys(
                    (est.get("pendencias") or []) +
                    ["estabelecimento — confirmar o espaço do evento "
                     "(produtor)",
                     "endereço do local — pendente (produtor)"]))
                est["observacoes"] = ((est.get("observacoes") or "") +
                    " Candidato do Maps em %s/%s rejeitado por divergir "
                    "da cidade informada (%s) — não gravado."
                    % (cand.get("cidade"), cand.get("uf") or "?",
                       est.get("cidade"))).strip()
            if resp == "sim" and _eh_resultado_regiao(cand, est):
                # Região confirmada: registra região + cidade/bairro/
                # endereço, mas o LOCAL fica a confirmar. O nome extraído
                # ("Muro Alto") move para a região; o local é limpo.
                if cand.get("nome"):
                    est["local_regiao"] = cand["nome"]
                    _set_campo_estado(est, "local_regiao", "CONFIRMADO")
                    est["local_regiao_validada"] = True
                    est["maps_estado"] = "regiao_confirmada"
                est["local"] = None
                if cand.get("cidade"):
                    est["cidade"] = cand["cidade"]
                    _set_campo_estado(est, "cidade", "CONFIRMADO")
                    est.setdefault("perguntas_repetidas", {})["cidade_bairro"] = 0
                if cand.get("uf"):
                    est["uf"] = cand["uf"]
                if cand.get("bairro"):
                    est["bairro"] = cand["bairro"]
                    _set_campo_estado(est, "bairro", "CONFIRMADO")
                    est.setdefault("perguntas_repetidas", {})["cidade_bairro"] = 0
                if cand.get("endereco"):
                    est["endereco"] = cand["endereco"]
                    _set_campo_estado(est, "endereco", "CONFIRMADO")
                est.setdefault("campo_origem", {})["local_regiao"] = "maps"
                est.setdefault("campo_origem", {})["endereco"] = "maps"
                est["pendencias"] = list(dict.fromkeys(
                    (est.get("pendencias") or []) +
                    ["estabelecimento dentro da região %s — confirmar "
                     "o espaço do evento (produtor)"
                     % est.get("local_regiao")]))
                for registro in (est.get("log_places") or []):
                    if registro.get("confirmacao_cliente") is None:
                        registro["confirmacao_cliente"] = "sim"
                        break
            elif resp == "sim":
                if cand.get("nome"):
                    est["local"] = cand["nome"]
                    _set_campo_estado(est, "local", "CONFIRMADO")
                if cand.get("cidade"):
                    est["cidade"] = cand["cidade"]
                    _set_campo_estado(est, "cidade", "CONFIRMADO")
                    est.setdefault("perguntas_repetidas", {})["cidade_bairro"] = 0
                if cand.get("uf"):
                    est["uf"] = cand["uf"]
                if cand.get("bairro"):
                    est["bairro"] = cand["bairro"]
                    _set_campo_estado(est, "bairro", "CONFIRMADO")
                    est.setdefault("perguntas_repetidas", {})["cidade_bairro"] = 0
                if cand.get("endereco"):
                    est["endereco"] = cand["endereco"]
                    _set_campo_estado(est, "endereco", "CONFIRMADO")
                # V2.2.3 — local validado pelo Maps: origem registrada e
                # endereço confirmado (o endereço completo não precisa ser
                # perguntado de novo).
                est["local_validado"] = True
                est["maps_estado"] = "confirmado"
                est["local_tipo"] = "estabelecimento"
                est["local_rebusca_apos_rejeicao"] = False
                est.setdefault("campo_origem", {})["local"] = "maps"
                est.setdefault("campo_origem", {})["endereco"] = "maps"
                _limpar_pendencias_campo(est, "local")
                _limpar_pendencias_campo(est, "cidade")
                _limpar_pendencias_campo(est, "bairro")
                for registro in (est.get("log_places") or []):
                    if registro.get("confirmacao_cliente") is None:
                        registro["confirmacao_cliente"] = "sim"
                        break
            elif resp == "nao":
                # V2.2.3 — candidato rejeitado: registra no log. A busca NÃO
                # é refeita com o mesmo nome (evita o loop de confirmação);
                # a etapa 5 pede cidade/bairro/referência, e uma nova busca
                # só acontece se o cliente corrigir o nome do local.
                for registro in (est.get("log_places") or []):
                    if registro.get("confirmacao_cliente") is None:
                        registro["confirmacao_cliente"] = "nao"
                        break
                # V2.2.4 — rejeição COM correção (a mensagem trouxe cidade
                # ou local, ex.: "na verdade não é esse, é na balrom aqui
                # mesm em recife"): a busca É refeita com a referência
                # corrigida — uma só vez por correção (o flag evita o loop
                # de confirmação). Sem correção na mensagem, a busca não é
                # refeita (regra V2.2.3).
                if (info.get("cidade") or info.get("local")) \
                        and not est.get("local_rebusca_apos_rejeicao"):
                    est["local_busca_feita"] = False
                    est["local_rebusca_apos_rejeicao"] = True
            elif resp is None and geracao_ok:
                # V2.2.5 — resposta que não é sim/não ("esse mesmo!" era
                # resp=None na V2.2.4 — hoje é sim; ficam os casos
                # restantes). Três situações, em ordem:
                # (a) CORREÇÃO DE LOCAL/CIDADE: lugar diferente do atual
                # e do candidato (abreviação do mesmo NÃO é correção —
                # "na balrom" não re-busca "Balrom Recepcoes") ou cidade
                # diferente da atual e da do candidato. Busca refeita
                # uma só vez (mesma regra do ramo "nao", V2.2.4).
                # (b) DADO NOVO SEM CORREÇÃO (cidade/bairro, ou o mesmo
                # local abreviado — V2.1-21: "é em Recife, no bairro Boa
                # Viagem"): registra e segue — a confirmação NÃO se
                # repete e a busca NÃO é refeita.
                # (c) RESPOSTA ININTELIGÍVEL ("ue kkkk", "vc ja mandou
                # aqui"): esclarece uma só vez, sem descartar o
                # candidato; na 2ª seguida, descarta e a etapa 5 resolve.
                novo_local = (info.get("local") or "").strip()
                nova_cidade = (info.get("cidade") or "").strip()
                local_diferente = bool(
                    novo_local
                    and not _mesmo_local(novo_local, est.get("local"))
                    and not _mesmo_local(novo_local, cand.get("nome")))
                cidade_diferente = bool(
                    nova_cidade
                    and _normalizar(nova_cidade)
                    != _normalizar(est.get("cidade") or "")
                    and _normalizar(nova_cidade)
                    != _normalizar(cand.get("cidade") or ""))
                if (local_diferente or cidade_diferente) \
                        and not est.get("local_rebusca_apos_rejeicao"):
                    est["local_candidato"] = None
                    est["local_busca_feita"] = False
                    est["local_rebusca_apos_rejeicao"] = True
                elif novo_local or nova_cidade:
                    # Dado novo, sem correção: o candidato sai da mesa
                    # sem re-busca — a etapa 5 avança com o dado novo
                    # (cidade/bairro já preenchidos → próximo passo).
                    est["local_candidato"] = None
                elif not est.get("local_confirmacao_reperguntada"):
                    # Esclarece uma só vez e aguarda a resposta.
                    est["local_confirmacao_reperguntada"] = True
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "confirmar_local",
                            "mensagens": [msg_confirmacao_local_esclarecer(est)],
                            "estado": est}
                else:
                    # 2ª resposta ininteligível seguida: descarta o
                    # candidato e deixa a etapa 5 resolver (não trava o
                    # atendimento).
                    est["local_candidato"] = None

        # Espelha o evento na oportunidade ativa (memória por evento).
        self._atualizar_oportunidade_ativa(est)

        # Divergência de data: esclarece antes de agenda/etapas.
        if est.get("data_divergente"):
            _div = est["data_divergente"]
            msgs_div = []
            if est.get("etapa") == 1 and not est.get("saudacao_enviada"):
                est["saudacao_enviada"] = True
                est["etapa"] = 3
                msgs_div.append(msg_recepcao(
                    est.get("nome"), est.get("perfil_tom"),
                    _saudacao_cliente(texto),
                    intencao=_intencao_primeira_mensagem(info)))
            if msg_preferencia:
                msgs_div.append(msg_preferencia)
            msgs_div.append(
                "Só pra eu anotar certinho: a data é %s ou %s? 😊"
                % (_div.get("luna"), _div.get("complemento")))
            est["status"] = "03"
            est["ultima_pergunta"] = "data"
            est["ultima_pergunta_turno"] = est.get("turno", 0)
            est["perguntas_combinadas"] = ["data"]
            self.salvar()
            return {"acao": "esclarecer_data", "mensagens": msgs_div,
                    "estado": est}

        # RENATA V2.2.2 — tempo ambíguo ("2h" sem contexto: horário ou
        # duração?). Ordem do marketing: (c) informações anteriores da
        # conversa — se um dos dois campos já está preenchido, o valor é
        # o outro campo; (e) se ainda ambíguo, pergunta ao cliente —
        # SOMENTE aqui, nunca inventa. Na 2ª ambiguidade seguida,
        # registra pendência para o Alex e segue sem preencher nenhum
        # dos dois campos. A resposta ao esclarecimento ("horário" ou
        # "duração") resolve o valor guardado em tempo_ambiguo_valor.
        if est.get("tempo_ambiguo_valor") is not None \
                and not info.get("tempo_ambiguo"):
            n_amb = est["tempo_ambiguo_valor"]
            tnorm = (texto or "").lower()
            eh_horario = bool(re.search(r"horário|horario", tnorm))
            eh_duracao = bool(re.search(r"duraç", tnorm))
            if eh_horario and not eh_duracao and not est.get("horario"):
                est["horario"] = "%02d:00" % n_amb
                _set_campo_estado(est, "horario",
                    "APROXIMADO" if 4 <= n_amb <= 11 else "CONFIRMADO")
                est.setdefault("perguntas_repetidas", {})["horario"] = 0
                est["tempo_ambiguo_valor"] = None
                est["tempo_ambiguo_vezes"] = 0
                est["ultima_pergunta"] = None
            elif eh_duracao and not eh_horario \
                    and not est.get("duracao"):
                if 1 <= n_amb <= 3:
                    est["duracao"] = _fmt_duracao_horas(n_amb)
                    _set_campo_estado(est, "duracao", "CONFIRMADO")
                else:
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["duração acima de 3h (%d horas) — encaminhar "
                         "exceção ao Alex" % n_amb]))
                est.setdefault("perguntas_repetidas", {})["duracao"] = 0
                est["tempo_ambiguo_valor"] = None
                est["tempo_ambiguo_vezes"] = 0
                est["ultima_pergunta"] = None
            elif info.get("horario") or info.get("duracao") \
                    or info.get("duracao_acima"):
                # O cliente respondeu com um dado novo: descarta o ambíguo.
                est["tempo_ambiguo_valor"] = None
                est["tempo_ambiguo_vezes"] = 0
        if info.get("tempo_ambiguo"):
            n_amb = info["tempo_ambiguo"].get("valor")
            resolvido = None
            if est.get("horario") and not est.get("duracao"):
                if 1 <= n_amb <= 3:
                    est["duracao"] = _fmt_duracao_horas(n_amb)
                    _set_campo_estado(est, "duracao", "CONFIRMADO")
                    est.setdefault("perguntas_repetidas", {})["duracao"] = 0
                    resolvido = "duracao"
                elif 3 < n_amb <= 12:
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["duração acima de 3h (%d horas) — encaminhar "
                         "exceção ao Alex" % n_amb]))
                    resolvido = "duracao_acima"
            elif est.get("duracao") and not est.get("horario"):
                est["horario"] = "%02d:00" % n_amb
                _set_campo_estado(est, "horario",
                    "APROXIMADO" if 4 <= n_amb <= 11 else "CONFIRMADO")
                est.setdefault("perguntas_repetidas", {})["horario"] = 0
                resolvido = "horario"
            if resolvido is not None:
                est["tempo_ambiguo_vezes"] = 0
                est["ultima_pergunta"] = None
            else:
                vezes = (est.get("tempo_ambiguo_vezes") or 0) + 1
                est["tempo_ambiguo_vezes"] = vezes
                if vezes >= 2:
                    # 2ª ambiguidade seguida: pendência para o Alex, segue
                    # sem inventar nenhum dos dois campos.
                    est["tempo_ambiguo_vezes"] = 0
                    est["tempo_ambiguo_valor"] = None
                    est["ultima_pergunta"] = None
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["horário/duração ambíguo ('%dh') — confirmar com "
                         "o cliente" % n_amb]))
                else:
                    est["tempo_ambiguo_valor"] = n_amb
                    est["ultima_pergunta"] = "tempo_ambiguo"
                    msg = MSG_TEMPO_ESCLARECER % ("%dh" % n_amb)
                    if pergunta_preco:
                        msg = _prefixo_preco(est) + msg
                    self.salvar()
                    return {"acao": "esclarecer_tempo", "mensagens": [msg],
                            "estado": est}

        # RENATA V2.2.3 — término (GAP-3): recalcula sempre que início ou
        # duração mudam (o campo pode ter vindo do loop, da anáfora ou da
        # resolução de ambiguidade acima).
        _atualizar_termino(est)
        # RENATA V2.2.3 — momento 2 da Agenda: horário e duração definidos
        # (ou alterados) → re-consulta o intervalo, em silêncio (a decisão
        # final é do Alex; o resultado atualizado vai para a ficha).
        resultado_intervalo = self._reconsultar_intervalo(est)
        if resultado_intervalo is not None:
            self._aplicar_resultado_agenda(est, [], resultado_intervalo,
                                           silencioso=True)

        # V2.2.4 — "Eu ja falei" (teste 1 ao vivo, 11/12/2026: o cliente
        # já tinha dito o dia 14 e a Renata perguntou a data de novo):
        # reconhece o que foi dito e pede só o mês, sem consultar a
        # agenda com data ambígua.
        if info.get("ja_falei") and not est.get("data") \
                and (est.get("data_parcial") or {}).get("dia") \
                and _campo_pendente(est, "data"):
            dia = est["data_parcial"]["dia"]
            est["data_parcial"].setdefault("mes_sugerido", agora.month)
            est["ultima_pergunta"] = "data"
            est["perguntas_combinadas"] = ["data"]
            est["ultima_pergunta_turno"] = est.get("turno", 0)
            est["data_mes_perguntado_turno"] = est.get("turno", 0)
            self.salvar()
            return {"acao": "confirmar_mes",
                    "mensagens": [MSG_DATA_JA_FALEI % dia],
                    "estado": est}

        # RENATA V2.2 — desvio de preço (humanização, marketing 11/12/2026):
        # 1ª pergunta de preço: em vez do texto formal, a Renata desvia
        # com naturalidade para a próxima pergunta da qualificação (data,
        # tipo, som ou local). Só uma vez por atendimento
        # (desvio_preco_enviado); a partir da 2ª pergunta, o fluxo normal
        # usa MSG_CONFIDENCIAL e encaminha ao Alex (msg_preco_repetido).
        # O desvio conta como 1ª pergunta do campo desviado (anti-loop)
        # e, quando a intenção de orçamento exige, adia a consulta à
        # agenda (V2.1) com o mesmo roteamento da etapa 4, para a agenda
        # não ser consultada antes de tipo+data+cidade+horário+duração.
        # Quando a etapa é 1, a saudação vai junto (com o nome, se
        # conhecido); a qualificação continua a partir da próxima etapa.
        if (pergunta_preco and est.get("perguntas_preco", 0) == 1
                and not est.get("desvio_preco_enviado")
                and not info.get("intencao_contratacao_alta")):
            desvio, campo_desvio = _msg_desvio_preco(est)
            if desvio is not None:
                est["desvio_preco_enviado"] = True
                if campo_desvio == "data" and (est.get("data_parcial") or {}).get("dia"):
                    est["data_mes_perguntado_turno"] = est.get("turno", 0)
                if campo_desvio:
                    pr = est.setdefault("perguntas_repetidas", {})
                    pr[campo_desvio] = pr.get(campo_desvio, 0) + 1
                    # RENATA V2.2.2 — o desvio pergunta por um campo: a
                    # resposta do cliente é interpretada nesse contexto.
                    est["ultima_pergunta"] = campo_desvio
                msgs_desvio = []
                etapa_era_1 = est["etapa"] == 1
                if etapa_era_1 and not est.get("saudacao_enviada"):
                    est["status"] = "02"
                    est["saudacao_enviada"] = True
                    msgs_desvio.append(msg_recepcao(
                        est.get("nome"), est.get("perfil_tom"),
                        _saudacao_cliente(texto),
                        intencao=_intencao_primeira_mensagem(info)))
                if msg_correcao:
                    msgs_desvio.append(msg_correcao)
                msgs_desvio.append(desvio)
                est["status"] = "03"
                # Adiamento da agenda (V2.1): só quando a data JÁ está
                # conhecida — é a mesma guarda da etapa 4 (sem data, a
                # etapa 4 nem roda e o adiamento não é acionado; o desvio
                # da data conta como 1ª pergunta e o anti-loop segue
                # na etapa 3). Com data conhecida, replica o roteamento
                # da etapa 4 para a agenda não ser consultada antes de
                # tipo+data+cidade+horário+duração.
                if est.get("data") and self._deve_deferir_agenda(est, info):
                    est["agenda_deferida"] = True
                    if not est.get("tipo_evento"):
                        est["etapa"] = 8
                    elif _falta_localizacao(est):
                        est["etapa"] = 5
                    elif _campo_pendente(est, "horario"):
                        est["etapa"] = 6
                    elif _campo_pendente(est, "duracao"):
                        est["etapa"] = 7
                    else:
                        est["etapa"] = 9
                elif est["etapa"] in (1, 2):
                    # A saudação já foi enviada (etapa 1) ou o turno do
                    # desvio é a 2ª mensagem (etapa 2): a pergunta do
                    # desvio já foi feita, então a qualificação continua
                    # na etapa 3 (data) no próximo turno. Sem isso, uma
                    # resposta vaga no turno seguinte cai na etapa 2 e
                    # volta em silêncio (aguardar_cliente sem mensagem),
                    # quebrando o anti-loop.
                    est["etapa"] = 3
                self.salvar()
                return {"acao": "desviar_preco", "mensagens": msgs_desvio,
                        "estado": est}

        # Primeira mensagem comercial -> recepção (etapa 01).
        # Correção 11/12/2026 (bug do print 01:31): se a primeira mensagem
        # já traz informação útil (data, tipo, pergunta de preço...), não
        # desperdiçar o turno só com a saudação — ela vai junto com a
        # próxima pergunta útil, no mesmo turno. Sem isso, após um reinício
        # do Render (estado perdido) o cliente que já tinha dado a data
        # recebia a saudação de novo e ficava preso na etapa 2 em silêncio.
        msgs_iniciais = []
        if est["etapa"] == 1:
            est["status"] = "02"
            est["etapa"] = 2
            # RENATA V2.3 — saudação ÚNICA persistente: a Kamily foi
            # saudada 20:09 e de novo 21:16 porque o estado se perdeu
            # no reinício (antes do disco persistente, ~21:11) e a
            # etapa voltou a 1. Com o flag gravado no estado, mesmo se
            # a etapa regredir a saudação não se repete. (Perda TOTAL
            # de estado continua indistinguível de contato novo — a
            # mitigação é o disco persistente, já contratado.)
            if not _tem_info_util(info) \
                    and info.get("ja_conhece") is None:
                # Agrupamento 3s: "Oi" + "Já conheço vocês" no mesmo
                # turno não pode parar na recepção — a conexão
                # ("Que massa!") e a próxima pergunta vão juntas.
                msgs_rec = []
                if not est.get("saudacao_enviada"):
                    est["saudacao_enviada"] = True
                    msgs_rec.append(msg_recepcao(
                        est.get("nome"), est.get("perfil_tom"),
                        _saudacao_cliente(texto),
                        intencao=_intencao_primeira_mensagem(info)))
                self.salvar()
                if msg_preco_repetido:
                    msgs_rec.append(MSG_CONFIDENCIAL)
                return {"acao": "recepcao", "mensagens": msgs_rec,
                        "estado": est}
            if not est.get("saudacao_enviada"):
                est["saudacao_enviada"] = True
                msgs_iniciais = [msg_recepcao(
                    est.get("nome"), est.get("perfil_tom"),
                    _saudacao_cliente(texto),
                    intencao=_intencao_primeira_mensagem(info))]
            # RENATA V2.2 — humanização: quando a 1ª mensagem já traz
            # vários dados de uma vez, a Renata reconhece ("Showw! Já
            # ajuda bastante. 😊") — exemplo do marketing, 11/12/2026.
            # RENATA V2.2.2 — o reconhecimento varia ("Que ótimo!"/"Perfeito!")
            # para não virar frase repetitiva; a 1ª vez é sempre "Showw!".
            if _contar_info_rica(info) >= 3:
                msgs_iniciais.append(_variante(
                    "showw", ["Showw! Já ajuda bastante. 😊",
                              "Que ótimo! Já ajuda bastante. 😊",
                              "Perfeito! Já ajuda bastante. 😊"], est))
            # RENATA V2.3 — a pergunta de som primeiro foi REMOVIDA
            # (Adilson, 11/12/2026 ~22:58): estrutura de som, ambiente e
            # público são do Alex. Se o cliente informar espontaneamente,
            # registra e vai pro resumo — só não se pergunta.

        # Avança pelas etapas, pulando as já respondidas (não repetir perguntas).
        msgs = msgs_iniciais
        # RENATA V2.2 — confirmação calorosa de correção do cliente
        # ("Ahh, certo! 100 pessoas então 😊" — exemplo do marketing),
        # antes da próxima pergunta do fluxo.
        if msg_correcao:
            msgs.append(msg_correcao)
        if msg_preco_repetido:
            msgs.append(MSG_CONFIDENCIAL)
        if msg_preferencia:
            msgs.append(msg_preferencia)
        # V2.3.4: conexão emocional quando a ocasião é identificada
        # (uma vez; não no turno do fechamento, p/ não empilhar msgs).
        if est.get("tipo_evento") and not est.get(
                "conexao_ocasiao_enviada") and est.get("etapa", 2) < 12:
            _conexao = _msg_conexao_ocasiao(est)
            if _conexao:
                est["conexao_ocasiao_enviada"] = True
                msgs.append(_conexao)
        if info.get("pergunta_som"):
            # Som é do Alex: responde curto, sem prometer, e o fluxo
            # continua normalmente no mesmo turno.
            msgs.append(MSG_SOM_DESVIO)
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["estrutura de som — alinhar com o Alex (produtor)"]))
        if info.get("intencao_contratacao_alta"):
            # Intenção alta ≠ contratação: acelera o handoff mesmo com
            # campos pendentes; Alex alinha contrato/disponibilidade.
            for _campo, _rotulo in (
                    ("tipo_evento", "ocasião"), ("data", "data"),
                    ("local", "local"), ("horario", "horário"),
                    ("duracao", "duração"), ("estilos", "estilos"),
                    ("integrantes", "formação")):
                if not est.get(_campo) and not (
                        _campo == "integrantes" and (
                            est.get("formacao_preferencia")
                            or est.get("formacao_preferencia_solicitada"))):
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["%s — confirmar com o cliente (produtor)"
                         % _rotulo]))
            # V2.3.1 — handoff consolidado: sem mensagem separada de
            # intenção alta; a única mensagem final é o resumo
            # terminando com a passagem ao Alex.
            est["etapa"] = 13
        # V2.3.1 — pergunta pendente sem resposta e mensagem sem dado
        # novo (complemento solto, ex.: "de 2027" logo depois da data):
        # NÃO reformular a mesma pergunta no turno seguinte — aguarda
        # em silêncio (foi a pergunta de local duplicada do teste ao
        # vivo). Resposta vaga/"não sei"/intenção contam como tentativa
        # e seguem o fluxo normal (reformulação do anti-loop).
        # V2.3.2 — afirmação curta sem dado novo ("isso", "sim sim",
        # "é lá mesmo") logo depois de uma pergunta NÃO dispara a
        # reformulação da mesma pergunta no turno seguinte (casos
        # reais 12/12/2026: combinada horário+duração seguida de "Só
        # pra anotar: que horas começa?"; confirmação do local seguida
        # de repergunta de duração). Aguarda em silêncio; a pergunta
        # continua pendente e o anti-loop não é consumido. Confirmação
        # que resolveu algo (mês da data, candidato do Maps) já
        # preencheu campo/flag e não cai aqui.
        if est.get("ultima_pergunta") in ("horario", "duracao") \
                and not msgs \
                and _afirmacao_curta(texto) \
                and est.get("etapa", 3) < 12 \
                and est.get("ultima_pergunta_turno") is not None \
                and est["ultima_pergunta_turno"] >= est.get("turno", 0) - 2 \
                and (not est.get("campos_turno")
                     or set(est.get("campos_turno") or []) <= {"data"}) \
                and est.get("_confirmou_local_turno") != est.get("turno", 0) \
                and not est.get("local_candidato"):
            self.salvar()
            return {"acao": "aguardar_cliente", "mensagens": [],
                    "estado": est}
        _pergunta_pendente = est.get("ultima_pergunta")
        if _pergunta_pendente and not msgs \
                and not re.search(
                    r"^\s*(oi+|ol[áa]|bom dia|boa tarde|boa noite|"
                    r"e a[íi]|sim|certo|isso( mesmo)?|ok|beleza|"
                    r"entendi|aham|uhum)\b", _normalizar(texto)) \
                and est.get("etapa", 3) < 12 \
                and est.get("ultima_pergunta_turno") == est.get("turno", 0) - 1 \
                and not est.get("campos_turno") \
                and not any(info.get(c) for c in (
                    "pergunta_preco", "pede_humano", "resposta_vaga",
                    "indefinido", "a_definir", "confirmacao_anaforica",
                    "intencao_contratacao_alta", "pergunta_som",
                    "frustracao", "impaciencia", "confirma_contratacao",
                    "ja_conhece")) \
                and not any(info.get(c) for c in (
                    "data", "data_parcial", "horario", "duracao",
                    "local", "cidade", "bairro", "endereco",
                    "local_regiao", "tipo_evento", "ocasiao_informada",
                    "estilos", "integrantes", "formacao_preferencia",
                    "publico", "ambiente", "ambiente_tipo",
                    "som_no_local", "em_casa", "nome")):
            self.salvar()
            return {"acao": "aguardar_cliente", "mensagens": [],
                    "estado": est}
        while True:
            etapa = est["etapa"]
            if etapa == 2:  # conexão (conhece / não conhece)
                if est["ja_conhece"] is None:
                    # Correção 11/12/2026 (bug do print 01:25): a mensagem
                    # já trouxe data/tipo/pergunta de preço (ou o estado já
                    # tem esses dados de um turno anterior) — NÃO ficar em
                    # silêncio e NÃO repetir a saudação. Trata ja_conhece
                    # como não informado e segue para a etapa 3.
                    if _tem_info_util(info, est):
                        est["etapa"] = 3
                        continue
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "aguardar_cliente", "mensagens": msgs,
                            "estado": est}
                msgs.append(MSG_CONEXAO_CONHECE if est["ja_conhece"]
                            else MSG_CONEXAO_NAO_CONHECE)
                est["etapa"] = 3
            elif etapa == 3:  # data
                if est["data"] is None and not est["data_indefinida"] \
                        and _estado_campo(est, "data") not in (
                            "INDEFINIDO_PELO_CLIENTE", "PENDENTE_HUMANO"):
                    # V2.2.4 — data PARCIAL: reconhece a parte já recebida
                    # e pergunta só o que falta ("Dia 14 agora de dezembro
                    # mesmo?"). Nunca consulta a agenda com mês ambíguo.
                    if (est.get("data_parcial") or {}).get("dia"):
                        est["data_parcial"].setdefault(
                            "mes_sugerido", agora.month)
                        msg_parcial = MSG_DATA_PARCIAL % (
                            est["data_parcial"]["dia"],
                            _nome_mes(est["data_parcial"]["mes_sugerido"]))
                        est["data_mes_perguntado_turno"] = est.get("turno", 0)
                        deve, msg = self._perguntar_campo(
                            est, "data", msg_parcial, msg_parcial)
                    else:
                        deve, msg = self._perguntar_campo(
                            est, "data", MSG_DATA, MSG_DATA_REFORM)
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_data", "mensagens": msgs,
                                "estado": est}
                    # Anti-loop: 3ª tentativa sem avanço — pendência humana,
                    # avança sem perguntar de novo.
                est["etapa"] = 4
            elif etapa == 4:  # disponibilidade
                if est["data"] and not est["data_indefinida"]:
                    if self._deve_deferir_agenda(est, info):
                        # RENATA V2.1 (marketing, fluxo 13 passos): com
                        # intenção de orçamento, a agenda só é consultada
                        # depois de tipo+data+cidade/bairro+horário/duração.
                        est["agenda_deferida"] = True
                        if not est.get("tipo_evento"):
                            est["etapa"] = 8
                        elif _falta_localizacao(est):
                            est["etapa"] = 5
                        elif _campo_pendente(est, "horario"):
                            est["etapa"] = 6
                        elif _campo_pendente(est, "duracao"):
                            est["etapa"] = 7
                        else:
                            est["etapa"] = 9
                    else:
                        # V2.2.3 — momento 1 (preliminar, na data) ou
                        # momento 2 (intervalo, com horário+duração).
                        momento = ("intervalo" if est.get("horario")
                                   and est.get("duracao") else "preliminar")
                        resultado = self._consultar(
                            est["data"], horario=est.get("horario"),
                            duracao_horas=_duracao_horas(est.get("duracao")),
                            momento=momento, est=est)
                        self._aplicar_resultado_agenda(est, msgs, resultado)
                        est["etapa"] = 5
                else:
                    est["etapa"] = 5
            elif etapa == 5:  # localização: estabelecimento -> cidade/bairro
                # -> endereço completo (opcional). Cidade/bairro ANTES do
                # endereço completo (fluxo 13 passos); o endereço nunca
                # repete a pergunta de local ("Qual o endereço do seu
                # evento?") quando o local já foi informado.
                # V2.2.3 — residência × estabelecimento: o cliente disse
                # "em casa" E mencionou um estabelecimento — esclarecer
                # onde o show acontece antes de confirmar o endereço.
                if est.get("em_casa") and est.get("local") \
                        and est.get("local_tipo") is None:
                    est["local_tipo"] = "a_confirmar"
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["confirmar se o evento é na residência ou no "
                         "estabelecimento (produtor)"]))
                    deve, msg = self._perguntar_campo(
                        est, "local_tipo",
                        MSG_LOCAL_RESIDENCIA_OU_ESTABELECIMENTO
                        % est["local"],
                        MSG_LOCAL_RESIDENCIA_OU_ESTABELECIMENTO_REFORM
                        % est["local"])
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_local_tipo",
                                "mensagens": msgs, "estado": est}
                    est["etapa"] = 6
                elif not est["local"] and not est["cidade"] \
                        and not est["bairro"] \
                        and _campo_pendente(est, "local"):
                    # V2.2.5 — pergunta feita no turno anterior e o cliente
                    # respondeu outro campo ("as 15"): não re-pergunta o
                    # local agora (Bug 6) — aguarda em silêncio, sem
                    # avançar a etapa; no turno seguinte o anti-loop
                    # reformula normalmente.
                    if self._pergunta_adiada(est, "local"):
                        self.salvar()
                        return {"acao": "aguardar_local",
                                "mensagens": msgs, "estado": est}
                    deve, msg = self._perguntar_campo(
                        est, "local", MSG_LOCAL, msg_local_reform(est))
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_local", "mensagens": msgs,
                                "estado": est}
                    # Anti-loop: sem avanço após 2 perguntas — pendência
                    # humana, avança sem perguntar de novo.
                    est["etapa"] = 6
                elif est["local"] and not est.get("local_validado"):
                    # V2.2.3 — localização é etapa OBRIGATÓRIA: a busca
                    # Places acontece sempre que o local não está validado
                    # — a cidade/bairro conhecida vira CONTEXTO da consulta,
                    # não motivo para pular a busca (era o bug dos testes ao
                    # vivo: "Pub Pizza em Camaragibe" nunca foi buscado).
                    # Residência não vai ao Maps (não é estabelecimento).
                    if est.get("local_tipo") != "residencia" \
                            and not est.get("local_busca_feita"):
                        est["local_busca_feita"] = True
                        cand, _reg = self._buscar_local_candidato(
                            est["local"], cidade=est.get("cidade"),
                            bairro=est.get("bairro"), est=est,
                            texto_original=est.get("local_texto_original")
                            or est.get("local"),
                            mensagem_disparo=texto)
                        if cand is not None:
                            msg_conf = self._mensagem_confirmacao_local(cand)
                            if msg_conf and cand.get("_nome_divergente"):
                                msg_conf = (
                                    "Encontrei um estabelecimento com "
                                    "nome parecido, mas queria confirmar "
                                    "pra não te passar um endereço "
                                    "errado 😊 " + msg_conf)
                            # V2.2.5 — pre-send check (2ª barreira, item 03):
                            # só apresenta o candidato se o local ainda é
                            # o buscado e a geração é a atual.
                            if msg_conf and self._pode_apresentar_candidato(
                                    est, cand, est["local"]):
                                if est.get("local_candidato") is not None:
                                    # Candidato anterior descartado sem
                                    # resposta: marca no log (item 02).
                                    for registro in (est.get("log_places") or [])[:-1]:
                                        if registro.get("confirmacao_cliente") is None:
                                            registro["confirmacao_cliente"] = "descartado"
                                            break
                                est["local_candidato"] = cand
                                est["maps_estado"] = "aguardando_confirmacao"
                                est["local_confirmacao_reperguntada"] = False
                                msgs.append(msg_conf)
                                est["status"] = "03"
                                self.salvar()
                                return {"acao": "confirmar_local",
                                        "mensagens": msgs, "estado": est}
                        elif _reg.get("motivo_sem_pesquisa") == "somente_cidade":
                            # V2.2.4 — a busca só devolveu a cidade: cidade
                            # não é estabelecimento — o espaço do evento
                            # fica a confirmar (produtor).
                            est["pendencias"] = list(dict.fromkeys(
                                (est.get("pendencias") or []) +
                                ["estabelecimento — confirmar o espaço do "
                                 "evento (produtor)"]))
                        elif _reg.get("motivo_sem_pesquisa") == "cidade_divergente":
                            # V2.3.2 — só candidato(s) de outra cidade/UF:
                            # nunca apresentar como confirmação simples.
                            # Pede localização/endereço uma vez; sem
                            # resposta, endereço pendente pro Alex.
                            est["pendencias"] = list(dict.fromkeys(
                                (est.get("pendencias") or []) +
                                ["estabelecimento — confirmar o espaço do "
                                 "evento (produtor)",
                                 "endereço do local — pendente (produtor)"]))
                            if not est.get("local_divergente_perguntado"):
                                est["local_divergente_perguntado"] = True
                                est["endereco_perguntado"] = True
                                msgs.append(MSG_LOCAL_NAO_ENCONTRADO)
                                est["status"] = "03"
                                self.salvar()
                                return {"acao": "pedir_localizacao",
                                        "mensagens": msgs, "estado": est}
                    if _falta_localizacao(est):
                        reform = (
                            "Só pra confirmar, o evento é no %s — em qual "
                            "cidade e bairro fica?" % est["local"])
                        # V2.2.5 — mesma guarda de pergunta adiada (Bug 6):
                        # cidade/bairro perguntado no turno anterior e o
                        # cliente respondeu outro campo — aguarda em
                        # silêncio, sem repetir a pergunta.
                        if self._pergunta_adiada(est, "cidade_bairro"):
                            self.salvar()
                            return {"acao": "aguardar_cidade_bairro",
                                    "mensagens": msgs, "estado": est}
                        deve, msg = self._perguntar_campo(
                            est, "cidade_bairro", MSG_CIDADE_BAIRRO, reform)
                        if deve:
                            msgs.append(msg)
                            est["status"] = "03"
                            self.salvar()
                            return {"acao": "perguntar_cidade_bairro",
                                    "mensagens": msgs, "estado": est}
                        est["etapa"] = 6
                elif est.get("local_regiao") \
                        and not est.get("local_regiao_validada") \
                        and not est.get("local_busca_feita"):
                    # V2.2.4 — região sem estabelecimento (ex.: "Muro Alto,
                    # em Ipojuca"): a região é buscada no Maps para
                    # confirmar (a confirmação preserva o endereço da
                    # região; o estabelecimento dentro dela fica a
                    # identificar — região NÃO é o lugar do show).
                    est["local_busca_feita"] = True
                    cand, _reg = self._buscar_local_candidato(
                        est["local_regiao"], cidade=est.get("cidade"),
                        bairro=est.get("bairro"), est=est,
                        texto_original=est.get("local_regiao"),
                        mensagem_disparo=texto)
                    if cand is not None:
                        msg_conf = self._mensagem_confirmacao_local(cand)
                        if msg_conf and cand.get("_nome_divergente"):
                            msg_conf = (
                                "Encontrei um estabelecimento com "
                                "nome parecido, mas queria confirmar "
                                "pra não te passar um endereço "
                                "errado 😊 " + msg_conf)
                        # V2.2.5 — pre-send check (2ª barreira, item 03).
                        if msg_conf and self._pode_apresentar_candidato(
                                est, cand, est["local_regiao"]):
                            if est.get("local_candidato") is not None:
                                for registro in (est.get("log_places") or [])[:-1]:
                                    if registro.get("confirmacao_cliente") is None:
                                        registro["confirmacao_cliente"] = "descartado"
                                        break
                            est["local_candidato"] = cand
                            est["maps_estado"] = "aguardando_confirmacao"
                            est["local_confirmacao_reperguntada"] = False
                            msgs.append(msg_conf)
                            est["status"] = "03"
                            self.salvar()
                            return {"acao": "confirmar_local",
                                    "mensagens": msgs, "estado": est}
                    elif _reg.get("motivo_sem_pesquisa") == "cidade_divergente":
                        # V2.3.2 — região só achada em outra cidade/UF:
                        # não apresentar; pedir localização uma vez e
                        # deixar o endereço pendente pro Alex.
                        est["pendencias"] = list(dict.fromkeys(
                            (est.get("pendencias") or []) +
                            ["estabelecimento dentro da região %s — "
                             "confirmar o espaço do evento (produtor)"
                             % est.get("local_regiao"),
                             "endereço do local — pendente (produtor)"]))
                        if not est.get("local_divergente_perguntado"):
                            est["local_divergente_perguntado"] = True
                            est["endereco_perguntado"] = True
                            msgs.append(MSG_LOCAL_NAO_ENCONTRADO)
                            est["status"] = "03"
                            self.salvar()
                            return {"acao": "pedir_localizacao",
                                    "mensagens": msgs, "estado": est}
                elif est.get("local_regiao") \
                        and est.get("local_regiao_validada") \
                        and not est.get("local"):
                    # V2.3.1 — pergunta de tipo de espaço RETIRADA
                    # definitivamente (parecer do marketing 12/12/2026):
                    # classificar o espaço (hotel/condomínio/resort/
                    # residência) é dimensionamento do Alex, igual a
                    # som/ambiente/público. Era o loop do teste ao vivo
                    # (perguntou 3x sem aceitar "salão de festa"). Se o
                    # cliente informar espontaneamente, registra
                    # (ambiente_tipo/local); o estabelecimento dentro
                    # da região fica como pendência do produtor.
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["estabelecimento dentro da região %s — "
                         "confirmar o espaço do evento (produtor)"
                         % est.get("local_regiao")]))
                    est["etapa"] = 6
                # NÃO bloqueante — é perguntado uma só vez, junto com a
                # próxima pergunta do fluxo. Se o cliente não responder, a
                # pendência é marcada no processamento da mensagem seguinte
                # (ver abaixo, na atualização de campos).
                # (Correção da integração, 11/12/2026: a condição antiga era
                # "cidade OU bairro", então o endereço completo era pedido
                # com só a cidade conhecida — antes do bairro. O bairro NÃO
                # vira pergunta bloqueante aqui: a localização já se resolve
                # com cidade ou bairro + local (ver _falta_localizacao) e o
                # fluxo avança para o horário; o bairro fica pendente para o
                # Alex. Travar o fluxo no bairro quebrou 9 cenários V2.)
                if est["cidade"] and est["bairro"] and not est["endereco"] \
                        and _campo_pendente(est, "endereco"):
                    if not est.get("endereco_perguntado"):
                        if self._tem_pergunta_pendente_a_frente(est):
                            msgs.append(MSG_ENDERECO)
                            est["endereco_perguntado"] = True
                # V2.2.4 — só a cidade, sem estabelecimento: a cidade NÃO
                # é o lugar do show — o espaço fica a confirmar (produtor).
                if not est.get("local") and est.get("cidade") \
                        and not est.get("local_regiao") \
                        and not est.get("em_casa"):
                    est["pendencias"] = list(dict.fromkeys(
                        (est.get("pendencias") or []) +
                        ["estabelecimento — confirmar o espaço do "
                         "evento (produtor)"]))
                est["etapa"] = 6
            elif etapa == 6:  # horário
                if not est["horario"] and _campo_pendente(est, "horario"):
                    deve, msg = self._perguntar_campo(
                        est, "horario", MSG_HORARIO, MSG_HORARIO_REFORM)
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_horario", "mensagens": msgs,
                                "estado": est}
                est["etapa"] = 7
            elif etapa == 7:  # duração
                if not est["duracao"] and _campo_pendente(est, "duracao"):
                    deve, msg = self._perguntar_campo(
                        est, "duracao", MSG_DURACAO,
                        msg_duracao_reform(est))
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_duracao", "mensagens": msgs,
                                "estado": est}
                est["etapa"] = 8
            elif etapa == 8:  # tipo de evento
                if not est["tipo_evento"] and _campo_pendente(est, "tipo_evento"):
                    # RENATA V2 — sem tipo claro após 2 tentativas, registra
                    # a ambiguidade e pergunta explicitamente a ocasião.
                    est["tentativas_tipo"] = est.get("tentativas_tipo", 0) + 1
                    if est["tentativas_tipo"] >= 2:
                        est["pendencias"] = list(dict.fromkeys(
                            (est.get("pendencias") or []) +
                            ["tipo de evento não definido após 2 tentativas"
                             " — confirmar ocasião"]))
                    deve, msg = self._perguntar_campo(
                        est, "tipo_evento", MSG_TIPO, msg_tipo_reform(est))
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_tipo", "mensagens": msgs,
                                "estado": est}
                    # Anti-loop: 3ª tentativa sem avanço — pendência humana.
                est["etapa"] = self._etapa_apos_tipo(est)
            elif etapa == 9:  # som
                # RENATA V2.1 — consulta de agenda deferida (intenção de
                # orçamento): acontece AGORA, depois de tipo+data+cidade/
                # bairro+horário/duração (ou o máximo coletado).
                if est.get("agenda_deferida"):
                    if est.get("data") and not est.get("data_indefinida") \
                            and est.get("situacao_agenda") is None:
                        # V2.2.3 — momento 1 (preliminar) ou 2 (intervalo).
                        momento = ("intervalo" if est.get("horario")
                                   and est.get("duracao") else "preliminar")
                        resultado = self._consultar(
                            est["data"], horario=est.get("horario"),
                            duracao_horas=_duracao_horas(est.get("duracao")),
                            momento=momento, est=est)
                        self._aplicar_resultado_agenda(est, msgs, resultado)
                    est["agenda_deferida"] = False
                # RENATA V2.3 — som/ambiente/público NÃO são mais
                # perguntados (Adilson, 11/12/2026 ~22:58: é do Alex).
                # Informação espontânea já está no estado e vai pro
                # resumo; a avaliação interna fica p/ a ficha, sem
                # mensagem ao cliente.
                est["avaliacao_som"] = avaliar_som(
                    est["tipo_evento"], est["integrantes"], est["ambiente"],
                    est["publico"], est["som_no_local"])
                est["etapa"] = 10
            elif etapa == 10:  # repertório
                if not est["estilos"] and _campo_pendente(est, "estilos"):
                    deve, msg = self._perguntar_campo(
                        est, "estilos", MSG_REPERTORIO,
                        MSG_REPERTORIO_REFORM)
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_repertorio",
                                "mensagens": msgs, "estado": est}
                est["etapa"] = 11
            elif etapa == 11:  # formação
                # V2.2.4 — a preferência ("Completa") TAMBÉM resolve a
                # formação: sem ela, o "Completa" da Kamily (teste 3)
                # deixava integrantes vazio, a pergunta se repetia e o
                # resumo ficava sem formação (3/3 respondidas, 0/3 no
                # resumo).
                if not est["integrantes"] and not est["instrumentos_adicionais"] \
                        and not est.get("formacao_preferencia") \
                        and not est.get("formacao_preferencia_solicitada") \
                        and _campo_pendente(est, "integrantes"):
                    if info.get("indeciso_formacao"):
                        rec, _ = recomendar_formacao(est["estilos"], None,
                                                     indeciso=True)
                        msgs.extend(rec)
                        est["integrantes"] = 4
                        est["instrumentos_adicionais"] = ["guitarra"]
                        est["etapa"] = 12
                        continue
                    deve, msg = self._perguntar_campo(
                        est, "integrantes", msg_formacao(est),
                        MSG_FORMACAO_REFORM)
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_formacao",
                                "mensagens": msgs, "estado": est}
                # V2.3.4: comentário comercial com TODOS os estilos e
                # respeito à formação; sanfona só como sugestão quando
                # a formação comporta acréscimo.
                rec, sug = recomendar_formacao(
                    est["estilos"], est["integrantes"],
                    formacao_preferencia=est.get("formacao_preferencia"))
                _comentario = _msg_estilos_formacao(est)
                if _comentario and not est.get("comentario_estilos_enviado"):
                    est["comentario_estilos_enviado"] = True
                    msgs.append(_comentario)
                if rec and "sanfona" not in est["instrumentos_adicionais"] \
                        and "sanfona" not in (est.get("instrumentos_sugeridos") or []):
                    if not _comentario:
                        msgs.extend(rec)
                    # V2.2.3 — sugestão NÃO é escolha: a sanfona fica como
                    # SUGERIDA (não confirmada) até o cliente confirmar
                    # ("pode incluir a sanfona"). Antes ela entrava direto
                    # em instrumentos_adicionais, como se escolhida.
                    est["instrumentos_sugeridos"] = list(dict.fromkeys(
                        (est.get("instrumentos_sugeridos") or []) + sug))
                # Reavaliação do som agora que a formação é conhecida: a
                # decisão do som compacto depende do nº de integrantes, que
                # só foi definido aqui (etapa 11). Se a avaliação final pedir
                # estrutura maior e a mensagem ainda não foi enviada, envia
                # agora (uma só vez).
                # V2.3 — reavaliação só interna (ficha); nada de
                # mensagem de som ao cliente.
                est["avaliacao_som"] = avaliar_som(
                    est["tipo_evento"], est["integrantes"], est["ambiente"],
                    est["publico"], est["som_no_local"])
                est["etapa"] = 12
            elif etapa == 12:  # vídeos
                # RENATA V2 — se o fluxo voltou (ex.: mudança de público
                # reavaliou o som), não reenviar os vídeos de novo.
                if not est.get("videos_enviados"):
                    videos = selecionar_videos(
                        est["tipo_evento"], est["estilos"],
                        est["integrantes"],
                        ocasiao=est.get("ocasiao_informada"),
                        data=est.get("data"))
                    # V2.2.4 — nunca repetir vídeos já enviados na conversa.
                    ja_enviados = {v.get("id") for v in
                                   (est.get("videos_enviados") or [])}
                    videos = [v for v in videos if v["id"] not in ja_enviados]
                    est["videos_enviados"] = videos
                    # V2.3.1 — frase da ocasião + link(s), sem rótulo
                    # interno do catálogo. V2.3.4 decisão A: seleção
                    # pela OCASIÃO (regra do Adilson), apresentação
                    # personalizada pelos estilos — sem afirmar que o
                    # vídeo contém um estilo sem informação confiável.
                    if videos:
                        _msg_video = msg_videos(est["tipo_evento"], videos)
                        if est.get("pedido_video_explicito") and isinstance(
                                est["pedido_video_explicito"], str):
                            _msg_video += (
                                "\nE o registro de %s eu deixo anotado "
                                "pro Alex te mandar 😊"
                                % est["pedido_video_explicito"])
                        msgs.append(_msg_video)
                    # V2.3.4 decisão B: Instagram condicional — com
                    # Reel da ocasião já enviado, perfil só se pediu
                    # mais vídeos, não conhece o trabalho ou não há
                    # referência da ocasião. Links agrupados.
                    _quer_ig = (not videos
                                or est.get("pedido_mais_videos")
                                or est.get("ja_conhece") is False)
                    if _quer_ig:
                        if videos and msgs and "instagram.com/reel" in msgs[-1]:
                            msgs[-1] = msgs[-1] + "\n" + MSG_VIDEOS_COMPLEMENTO
                        else:
                            msgs.append(MSG_VIDEOS_COMPLEMENTO)
                est["etapa"] = 13
            elif etapa == 13:  # encaminhamento ao produtor (mesmo chat)
                # Modelo do Adilson (10/12/2026): brow e Alex usam o MESMO
                # WhatsApp Business. A Renata posta o RESUMO DO SEU EVENTO
                # no mesmo chat do cliente (o Alex lê ao abrir a conversa)
                # e envia a mensagem de passagem; depois a automação
                # suspende. V2.2.3: o NOVO LEAD sai do chat — a ficha
                # interna completa fica só no sistema (est["ficha"]).
                # V2.3.1 — handoff consolidado (parecer 12/12/2026):
                # UMA única mensagem final = o resumo organizado, que
                # já termina com a passagem ao Alex. Sem anunciar que
                # vai encaminhar, encaminhar e explicar de novo quem
                # assume (eram 3 mensagens redundantes). Depois, silêncio.
                # V2.3.2 — data consolidada tarde (mês confirmado depois
                # da etapa da agenda): consulta agora, em silêncio, com
                # a data completa — nunca com data parcial/ambígua.
                if est.get("data") and not est.get("data_indefinida") \
                        and est.get("situacao_agenda") is None:
                    momento = ("intervalo" if est.get("horario")
                               and est.get("duracao") else "preliminar")
                    resultado = self._consultar(
                        est["data"], horario=est.get("horario"),
                        duracao_horas=_duracao_horas(est.get("duracao")),
                        momento=momento, est=est)
                    self._aplicar_resultado_agenda(
                        est, msgs, resultado, silencioso=True)
                    est["agenda_deferida"] = False
                ficha_chat = gerar_resumo(est)
                est["ficha_chat"] = ficha_chat
                # V2.2.4 — VERIFICAÇÃO AUTOMÁTICA do resumo antes de gerar:
                # compara os campos estruturados validados com o texto do
                # resumo (data, horário, duração, formação, som, endereço
                # corrigido, cidade/endereço sem contradições, repertório,
                # nada interno, nunca valores). Problemas vão para o estado
                # (auditoria) — o resumo é enviado mesmo assim, porque a
                # verificação é um alarme de integridade, não um bloqueio.
                est["resumo_verificacao"] = _verificar_resumo(est, ficha_chat)
                msgs.append(ficha_chat)
                est["status"] = "05"
                est["etapa"] = 14
                est["encaminhado_alex"] = True
                # RENATA V2.3 — registro do handoff: aguardando a
                # confirmação de recebimento do Alex (assumir_humano,
                # atividade no app ou confirmar_handoff). Nunca reativar
                # a Renata automaticamente após falha de notificação.
                est["handoff"] = {
                    "encaminhado_em": agora.isoformat(),
                    "status": "aguardando_confirmacao",
                    "confirmado_em": None, "confirmado_por": None}
                # Jornada comercial V2: marca o relógio da proposta — a
                # proposta em si é do Alex (a Renata NÃO faz follow-up
                # pós-proposta; isso é do Alex — correção do marketing,
                # 11/12/2026 ~02:13). O campo só alimenta o estado
                # comercial "Aguardando decisão" (>24h sem resposta).
                est["proposta_enviada_em"] = agora.isoformat()
                est["ficha"] = gerar_ficha(est)  # ficha interna completa
                # RENATA V2 — a oportunidade ativa vai para "encaminhada".
                self._atualizar_oportunidade_ativa(est, status="encaminhada")
                self.salvar()
                return {"acao": "encaminhar_produtor", "mensagens": msgs,
                        "ficha": est["ficha"], "ficha_chat": ficha_chat,
                        "estado": est}
            else:  # etapa 14+ ou 99: atendimento concluído/encerrado
                self.salvar()
                return {"acao": "concluido", "mensagens": msgs, "estado": est}

    @staticmethod
    def _eh_pessoal(texto):
        """Mensagens pessoais ao Adilson / internas — não interferir (seção 3).
        Uma mensagem com intenção comercial (evento, show, contratação,
        orçamento) NÃO é pessoal, mesmo que mencione família
        ("aniversário da minha filha" é um evento, não uma conversa pessoal)."""
        t = _normalizar(texto)
        comerciais = ["aniversário", "aniversario", "niver", "casamento", "contratar",
                      "orçamento", "orcamento", "evento", "festa", "formatura",
                      "confraternização", "confraternizacao", "quinze anos",
                      "15 anos", "são joão", "sao joao", "réveillon",
                      "reveillon", "prefeitura", "disponibilidade", "cachê",
                      "cache", "show", "banda", "repertório", "repertorio",
                      "integrantes", "som no local", "estrutura de som"]
        if any(c in t for c in comerciais):
            return False
        padroes = [
            r"\b(oi|olá|ola|bom dia|boa tarde|boa noite)\b.*\b(adilson|di)\b",
            r"\b(saudade|saudades)\b",
            r"\b(família|familia|esposa|filho|filha|mãe|mae|pai)\b",
            r"\b(reunião|reuniao) (de|da|do) (família|familia|banda|músicos|musicos)\b",
            r"\b(ensaio|passagem de som)\b",
            r"\b(pagamento|recebi|transferi)\b.*\b(músico|musico|banda)\b",
        ]
        return any(re.search(p, t) for p in padroes)

    # -- follow-ups ---------------------------------------------------------
    def verificar_followups(self, agora=None):
        """Follow-ups 24h / 72h / 7 dias (seção 10). O de 7 dias exige
        autorização do produtor (campo 'autorizacao_produtor_7d')."""
        agora = agora or datetime.now()
        saidas = []
        for contato, est in self.contatos.items():
            if est["status"] != "03" or est["humano_ativo"] \
                    or est["followup_suspenso"] or not est["ultima_atividade"]:
                continue
            ultima = datetime.fromisoformat(est["ultima_atividade"])
            horas = (agora - ultima).total_seconds() / 3600
            if est["followup_estagio"] == 0 and horas >= 24:
                saidas.append({"contato": contato, "followup": "24h",
                               "mensagem": MSG_FOLLOWUP_24H})
                est["followup_estagio"] = 1
            elif est["followup_estagio"] == 1 and horas >= 72:
                saidas.append({"contato": contato, "followup": "72h",
                               "mensagem": MSG_FOLLOWUP_72H})
                est["followup_estagio"] = 2
            elif est["followup_estagio"] == 2 and horas >= 24 * 7 \
                    and est.get("autorizacao_produtor_7d"):
                saidas.append({"contato": contato, "followup": "7d",
                               "mensagem": MSG_FOLLOWUP_7D})
                est["followup_estagio"] = 3
        # RENATA V2.2 — caminho único de saída: os follow-ups também passam
        # por validar_saida (nenhum valor pode vazar ao cliente; se um
        # texto fosse bloqueado, o follow-up é descartado).
        saidas = [s for s in saidas if validar_saida([s["mensagem"]], {})]
        self.salvar()
        return saidas

    # -- controle humano -----------------------------------------------------
    def assumir_humano(self, contato):
        """Alex assume a qualquer momento (persiste — comprovado na
        homologação). Assumir também confirma o recebimento do handoff."""
        est = self._estado(contato)
        est["humano_ativo"] = True
        self._confirmar_handoff_estado(est, por="alex")
        self.salvar()
        return est

    def liberar_humano(self, contato):
        """Liberação é MANUAL do Alex/Adilson — nunca automática, nem
        após falha de notificação/envio."""
        est = self._estado(contato)
        est["humano_ativo"] = False
        self.salvar()
        return est

    @staticmethod
    def _confirmar_handoff_estado(est, por="alex", agora=None):
        h = est.get("handoff")
        if h and h.get("status") == "aguardando_confirmacao":
            h["status"] = "confirmado"
            h["confirmado_em"] = (agora or datetime.now()).isoformat()
            h["confirmado_por"] = por
            return True
        return False

    def confirmar_handoff(self, contato, por="alex", agora=None):
        """Registra que o Alex recebeu/viu o handoff (V2.3)."""
        est = self._estado(contato)
        ok = self._confirmar_handoff_estado(est, por=por, agora=agora)
        if ok:
            self.salvar()
        return ok

    def registrar_atividade_humana(self, contato, agora=None, eco_id=None,
                                   tipo=None):
        """Mensagem enviada pelo app (echo da Coexistência): o humano
        está na conversa — confirma o handoff e suspende a Renata.
        Nunca reativa automação. V2.3.3: registra o eco (metadados, sem
        conteúdo) e audita a tomada de controle; eco duplicado é
        idempotente. Retorna dict com o que aconteceu."""
        est = self._estado(contato)
        ja_humano = bool(est.get("humano_ativo"))
        eco_novo = None
        if eco_id and self.store is not None:
            try:
                eco_novo = self.store.registrar_eco(eco_id, contato, tipo)
            except Exception:
                eco_novo = None
        est["humano_ativo"] = True
        self._confirmar_handoff_estado(est, por="app", agora=agora)
        ativa = self._oportunidade_ativa(est)
        codigo = ativa.get("codigo") if ativa else None
        if ativa is not None:
            ativa["responsavel"] = "alex"
            if self.store is not None and codigo:
                try:
                    self.store.atualizar_oportunidade(
                        codigo, responsavel="alex")
                except Exception:
                    pass
        if not ja_humano or eco_novo:
            self._auditar("humano_app", "eco_controle_humano",
                          contato=contato, codigo=codigo,
                          detalhe="tipo=%s" % (tipo or "?"))
        self.salvar()
        return {"contato": contato, "humano_ativo": True,
                "ja_estava_humano": ja_humano, "eco_novo": eco_novo,
                "codigo": codigo}

    # -- comandos administrativos (V2.3.3) --------------------------------
    # Sintaxe reservada, só do número pessoal autorizado (validado no
    # webhook, com assinatura obrigatória). O Luna NÃO participa: é
    # parsing determinístico + validação do código DF-###.
    _RE_COMANDO_ADMIN = re.compile(
        r"^/(pendentes|status|assumir|liberar|encerrar)\b\s*(DF-\d+)?\s*$",
        re.IGNORECASE)

    def _oportunidade_por_codigo(self, codigo):
        codigo = str(codigo or "").upper()
        for contato, est in self.contatos.items():
            for opp in est.get("oportunidades") or []:
                if str(opp.get("codigo") or "").upper() == codigo:
                    return contato, est, opp
        if self.store is not None:
            reg = self.store.get_oportunidade_por_codigo(codigo)
            if reg:
                est = self._estado(reg["contato"])
                opp = {"id": reg["id"], "codigo": reg["codigo"],
                       "status": reg["status"],
                       "responsavel": reg["responsavel"]}
                opp.update(reg["dados"] or {})
                if not any(o.get("id") == reg["id"]
                           for o in est.get("oportunidades") or []):
                    est.setdefault("oportunidades", []).append(opp)
                return reg["contato"], est, opp
        return None, None, None

    def _resumo_atendimento_admin(self, contato, est, opp):
        nome = est.get("nome") or "sem nome"
        tipo = opp.get("tipo_evento") or est.get("tipo_evento") or "evento"
        data = opp.get("data") or est.get("data") or "sem data"
        resp = opp.get("responsavel") or "renata"
        return "%s — %s\n%s · %s · responsável: %s · status: %s" % (
            opp.get("codigo"), nome, tipo, data, resp,
            opp.get("status") or "aberta")

    def listar_pendentes_admin(self):
        """Texto da central do produtor: atendimentos abertos que
        precisam de atenção + pendências da fila."""
        linhas = []
        vistos = set()
        for contato, est in self.contatos.items():
            for opp in est.get("oportunidades") or []:
                if opp.get("status") == "encerrada":
                    continue
                if not (est.get("humano_ativo")
                        or est.get("encaminhado_alex")
                        or opp.get("responsavel") == "alex"):
                    continue
                if opp.get("codigo") in vistos:
                    continue
                vistos.add(opp.get("codigo"))
                linhas.append(self._resumo_atendimento_admin(
                    contato, est, opp))
        pendencias = []
        if self.store is not None:
            try:
                pendencias = self.store.list_pendencias()
            except Exception:
                pendencias = []
        partes = ["📋 Atendimentos pendentes"]
        partes.append("\n\n".join(linhas) if linhas
                      else "Nenhum atendimento aguardando você. ✅")
        if pendencias:
            partes.append("Pendências na fila: %d (ex.: %s)" % (
                len(pendencias),
                pendencias[0].get("descricao") or pendencias[0].get("tipo")))
        partes.append("Comandos: /assumir DF-### · /liberar DF-### · "
                      "/encerrar DF-### · /status DF-###")
        return "\n\n".join(partes)

    def processar_comando_admin(self, remetente, mensagem_id, texto,
                                codigo_citado=None, agora=None):
        """Executa um comando administrativo já autenticado pelo webhook
        (número autorizado + assinatura válida). Idempotente por
        mensagem_id. Retorna {"acao": "admin", "mensagens": [resposta
        para o número pessoal], ...} — a resposta NUNCA vai ao cliente."""
        texto_limpo = (texto or "").strip()
        m = self._RE_COMANDO_ADMIN.match(texto_limpo)
        if not m:
            return {"acao": "admin_invalido",
                    "mensagens": ["Comando não reconhecido. Use "
                                  "/pendentes, /status DF-###, "
                                  "/assumir DF-###, /liberar DF-### ou "
                                  "/encerrar DF-###."]}
        comando = m.group(1).lower()
        codigo = (m.group(2) or codigo_citado or "")
        codigo = codigo.upper() if codigo else None
        # Idempotência: mesmo message_id nunca executa duas vezes.
        if mensagem_id and self.store is not None:
            try:
                if self.store.comando_ja_processado(mensagem_id):
                    return {"acao": "admin_duplicado", "mensagens": []}
            except Exception:
                pass
        resultado = self._executar_comando_admin(comando, codigo)
        if mensagem_id and self.store is not None:
            try:
                self.store.marcar_comando_processado(
                    mensagem_id, comando="/%s %s" % (comando, codigo or ""),
                    resultado=resultado.get("acao"))
            except Exception:
                pass
        self._auditar("admin", "comando_%s" % comando,
                      contato=resultado.get("contato"), codigo=codigo,
                      detalhe=resultado.get("acao"))
        return resultado

    def _executar_comando_admin(self, comando, codigo):
        if comando == "pendentes":
            return {"acao": "admin_pendentes",
                    "mensagens": [self.listar_pendentes_admin()]}
        if not codigo:
            # Sem código NADA é alterado (marketing: nunca adivinhar).
            return {"acao": "admin_sem_codigo",
                    "mensagens": ["Qual atendimento? Manda o código, "
                                  "ex.: /%s DF-104.\n\n%s"
                                  % (comando,
                                     self.listar_pendentes_admin())]}
        contato, est, opp = self._oportunidade_por_codigo(codigo)
        if opp is None:
            return {"acao": "admin_codigo_invalido",
                    "mensagens": ["Não achei o atendimento %s. "
                                  "Confere o código em /pendentes."
                                  % codigo]}
        if comando == "status":
            return {"acao": "admin_status", "contato": contato,
                    "mensagens": [self._resumo_atendimento_admin(
                        contato, est, opp)]}
        if comando == "assumir":
            est["humano_ativo"] = True
            self._confirmar_handoff_estado(est, por="admin")
            opp["responsavel"] = "alex"
            if self.store is not None:
                self.store.atualizar_oportunidade(codigo,
                                                  responsavel="alex")
            self.salvar()
            return {"acao": "admin_assumido", "contato": contato,
                    "mensagens": ["✅ %s sob seu controle. A Renata "
                                  "fica em silêncio nessa conversa."
                                  % codigo]}
        if comando == "liberar":
            # Liberar devolve a conversa à Renata SEM mudar o status
            # comercial da oportunidade (não contrata nem cancela nada).
            est["humano_ativo"] = False
            est["encaminhado_alex"] = False
            est["sessao_encerrada"] = False
            opp["responsavel"] = "renata"
            if self.store is not None:
                self.store.atualizar_oportunidade(codigo,
                                                  responsavel="renata")
            self.salvar()
            return {"acao": "admin_liberado", "contato": contato,
                    "mensagens": ["✅ %s liberado para a Renata. "
                                  "Status comercial não mudou." % codigo]}
        if comando == "encerrar":
            # Encerrar fecha ESTA oportunidade; não apaga o cliente nem
            # mexe em outros eventos dele.
            opp["status"] = "encerrada"
            opp["responsavel"] = "alex"
            if est.get("oportunidade_ativa") == opp.get("id"):
                # Refinamento Astra (12/12): "encerrou" encerra a
                # SESSÃO HUMANA preservando o histórico; o retorno do
                # cliente NÃO vira atendimento novo automaticamente
                # (silêncio até comando/liberação explícita).
                est["humano_ativo"] = False
                est["encaminhado_alex"] = True
                est["sessao_encerrada"] = True
            if self.store is not None:
                self.store.atualizar_oportunidade(
                    codigo, status="encerrada", responsavel="alex")
            self.salvar()
            return {"acao": "admin_encerrado", "contato": contato,
                    "mensagens": ["✅ Atendimento %s encerrado. O "
                                  "histórico do cliente fica guardado."
                                  % codigo]}
        return {"acao": "admin_invalido", "mensagens": []}

    def registrar_falha_envio(self, contato, detalhe=""):
        """Falha de envio/notificação: registra pendência e MANTÉM o
        estado (encaminhado/humano) — a Renata nunca se reativa
        sozinha após falha."""
        est = self._estado(contato)
        est["pendencias"] = list(dict.fromkeys(
            (est.get("pendencias") or []) + [
                "falha de envio/notificacao — verificar manualmente"
                + ((" (%s)" % detalhe) if detalhe else "")]))
        # V2.3.3: também entra na fila persistente de pendências.
        self.criar_pendencia(contato, "falha_envio",
                             "falha de envio/notificacao"
                             + ((" (%s)" % detalhe) if detalhe else ""))
        self.salvar()
        return est

    def contadores_llm(self):
        """Contadores de chamadas ao Luna p/ o /health (V2.3).
        V2.4: inclui o resumo de métricas da condutora."""
        dados = dict(self.llm_contadores)
        if self.condutora_metricas is not None:
            dados["condutora"] = self.condutora_metricas.resumo()
        return dados

    # -- bloqueio (RENATA V2) ------------------------------------------------
    def bloquear(self, contato, motivo=None):
        """Bloqueia o contato: processar() passa a retornar
        ignorar_bloqueado sem responder. O estado BLOQUEADO persiste no
        SQLite e sobrevive a reinício."""
        est = self._estado(contato)
        est["bloqueado"] = True
        est["bloqueio_motivo"] = motivo
        if motivo:
            est["observacoes"] = ((est.get("observacoes") or "") +
                                  " Contato bloqueado: %s." % motivo).strip()
        self.salvar()
        return est

    def desbloquear(self, contato):
        """Desbloqueia o contato: o atendimento automático volta a responder
        (de onde parou — o estado foi preservado)."""
        est = self._estado(contato)
        est["bloqueado"] = False
        est["bloqueio_motivo"] = None
        self.salvar()
        return est


if __name__ == "__main__":
    print("Projeto Renata — simulador (DF-WA-RENATA-001). "
          "Execute testar_cenarios.py para rodar os cenários.")
