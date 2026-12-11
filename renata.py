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
Alex assume. A ficha postada no chat do cliente NÃO contém a referência
interna de cachê (CONFIDENCIAL) — essa fica só na ficha interna registrada.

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
- Referências financeiras internas CONFIDENCIAIS (seção 6) — usadas SOMENTE na
  ficha interna; NUNCA aparecem em mensagens ao cliente.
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
from datetime import datetime, timedelta

AUTOMATION_ID = "DF-WA-RENATA-001"
NOME_AUTOMACAO = "Atendimento Comercial Di Fernandez"
EXECUTOR = "Brow"
ATENDENTE = "Renata"
PRODUTOR = "Alex"
AGENDA_SHOWS_ID = "carinalho@gmail.com"  # Google Agenda "AGENDA DF" (validada 10/12/2026)

# ---------------------------------------------------------------------------
# Mensagens EXATAS da especificação (seção 5 e seção 7 e seção 10)
# ---------------------------------------------------------------------------
MSG_RECEPCAO = (
    "Oi, tudo bem? 😊 Prazer, sou a Renata, assistente virtual da equipe do "
    "Di Fernandez! Que bom ter você por aqui. Você já conhece o trabalho do "
    "Di ou está conhecendo agora?"
)
MSG_CONEXAO_CONHECE = (
    "Que massa! 😍 Vai ser um prazer ajudar você a planejar esse momento com a gente."
)
MSG_CONEXAO_NAO_CONHECE = (
    "Que bom ter a oportunidade de apresentar nosso trabalho! O Di Fernandez "
    "realiza shows personalizados para eventos, com um repertório pensado "
    "especialmente para cada ocasião. Vou te ajudar a planejar o seu evento "
    "com a gente!"
)
MSG_DATA = "Pra qual data você está planejando o evento?"
MSG_DISP_LIVRE = (
    "Que ótimo! Inicialmente, não identifiquei nenhum compromisso nessa data. "
    "Vamos continuar com algumas informações para planejar seu evento?"
)
MSG_DISP_CONFLITO = (
    "Temos um compromisso registrado nessa data, mas dependendo do horário e "
    "do local, podemos verificar a possibilidade de encaixar mais uma "
    "apresentação. Vou coletar algumas informações para nossa produção "
    "avaliar essa possibilidade, tudo bem?"
)
MSG_DISP_SEM_AGENDA = (
    "Vou encaminhar sua data para nossa produção verificar a disponibilidade certinho."
)
MSG_LOCAL = "Qual o endereço do seu evento?"
MSG_HORARIO = "Que horas você imagina começar o show?"
MSG_DURACAO = "Quanto tempo de show vocês estão pensando?"
MSG_TIPO = "Me conta um pouquinho sobre o evento. Qual será a ocasião?"
MSG_SOM = "O local já tem estrutura de som?"
MSG_AMBIENTE = "O evento será em um ambiente aberto, fechado ou parcialmente aberto?"
MSG_PUBLICO = "E aproximadamente quantas pessoas vocês estão esperando?"
MSG_REPERTORIO = (
    "Uma das coisas mais legais do nosso show é poder personalizar o repertório "
    "com músicas que tenham a sua cara. Quais estilos musicais vocês mais "
    "gostam ou gostariam de ouvir no evento?"
)
MSG_FORMACAO = (
    "Nosso show também pode ser personalizado na formação da banda! Temos desde "
    "uma formação mais compacta até uma banda completa, dependendo da proposta "
    "do evento. Vou te apresentar as opções para você escolher a ideal para o "
    "seu momento."
)
MSG_FORMACAO_RECOMENDA_4 = (
    "Para quem ainda não tem uma formação definida, costumamos recomendar nosso "
    "show com quatro integrantes. É uma formação bastante versátil e que "
    "funciona muito bem em diferentes tipos de evento!"
)
MSG_FORMACAO_SANFONA = (
    "Como vocês gostam de sertanejo e forró, também podemos acrescentar a "
    "sanfona à nossa formação. Ela traz um charme especial para esses estilos!"
)
MSG_VIDEOS = (
    "Agora que entendi um pouco melhor o que vocês estão procurando, vou te "
    "mostrar algumas apresentações para você conhecer ainda mais o nosso trabalho!"
)
MSG_ENCAMINHAMENTO = (
    "Perfeito! Já consegui reunir as principais informações sobre seu evento. 😊 "
    "Vou encaminhar tudo para o Alex, nosso produtor, que vai avaliar a melhor "
    "proposta para vocês e dar continuidade ao atendimento. Tenho certeza de "
    "que podemos planejar um momento muito especial juntos!"
)
MSG_SOM_MAIOR = (
    "Pelas características do seu evento, o ideal é trabalharmos com uma "
    "estrutura de som adequada ao espaço e ao público. Nossa produção vai "
    "avaliar essa necessidade junto com a proposta do show, para que tudo "
    "aconteça com a melhor qualidade possível."
)
MSG_FOLLOWUP_24H = (
    "Oi, tudo bem? 😊 Passando rapidinho para saber se podemos continuar "
    "planejando seu evento com a equipe do Di Fernandez. Fico à disposição "
    "para te ajudar!"
)
MSG_FOLLOWUP_72H = (
    "Oi! Espero que esteja tudo bem por aí. Você ainda está organizando seu "
    "evento? Se precisar de ajuda para definir a melhor formação de show, "
    "estou por aqui!"
)
MSG_FOLLOWUP_7D = (
    "Oi, tudo bem? Queria saber se você conseguiu avaliar nossa proposta para "
    "o seu evento e se ficou alguma dúvida que eu possa ajudar a esclarecer."
)

# Mensagens definidas NA IMPLEMENTAÇÃO (a especificação não traz texto exato
# para estes casos; mantêm o tom da Renata e não negociam valores).
MSG_HUMANO = "Claro! Vou encaminhar você para o atendimento da nossa produção. Um instante, por favor. 🙂"
MSG_DESCONTO = (
    "Entendi! Sobre valores e condições, quem avalia é o nosso produtor, o "
    "Alex. Vou encaminhar suas informações para ele, que vai preparar a "
    "melhor proposta para o seu evento. 😊"
)
MSG_CONFIDENCIAL = (
    "Os valores são definidos pela nossa produção conforme as características "
    "do seu evento. Vou encaminhar suas informações para o Alex, que vai "
    "preparar a proposta para você. 😊"
)
MSG_DURACAO_OPCOES = (
    "As opções são: 1 hora, 1 hora e 30 minutos, 2 horas, 2 horas e 30 minutos "
    "ou 3 horas."
)

# RENATA V2 — a Renata NUNCA confirma contratação (sem contrato/sinal).
# Quem confirma é o produtor. Reutilizada quando o cliente diz "fechado".
MSG_AGUARDANDO_CONTRATO = (
    "Que ótimo! 😊 Para confirmar a contratação, nosso produtor, o Alex, "
    "vai falar com você para alinhar o contrato e o sinal. Vou encaminhar "
    "suas informações para ele. 😊"
)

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
MSG_POS_FECHAMENTO = (
    "Esse assunto é com o Alex, nosso produtor, que está cuidando do seu "
    "evento. Deixei registrado aqui para ele dar continuidade. 😊"
)

# RENATA V2 — fronteira com o Alex: prazo mínimo sem contato para o
# reengagement por tempo. NÃO DEFINIDO: o marketing não fixou 30, 60 ou 90
# dias (correção 11/12/2026 ~02:13). None significa "não definido —
# reengagement por tempo DESABILITADO até o Adilson definir". A outra
# condição de reengagement (a data do evento anterior já passou) continua
# valendo independentemente do parâmetro. O valor pode ser configurado por
# instância (Renata(reengagement_dias_sem_contato=N)); NÃO inventar número.
REENGAGEMENT_DIAS_SEM_CONTATO = None

# RENATA V2 — mídia (áudio/foto/vídeo/documento): a Renata não interpreta o
# conteúdo; pede o conteúdo por escrito e registra a pendência.
def msg_midia(tipo_midia):
    rotulos = {"audio": "seu áudio", "imagem": "sua foto", "foto": "sua foto",
               "video": "seu vídeo", "vídeo": "seu vídeo",
               "documento": "seu documento"}
    rotulo = rotulos.get((tipo_midia or "").lower(), "sua mensagem")
    return (
        "Recebi %s! 😊 Para eu registrar certinho as informações do seu "
        "evento, você pode me escrever aqui o que você queria me dizer? "
        "Assim eu consigo encaminhar tudo para o Alex sem perder nenhum "
        "detalhe." % rotulo
    )

# Mensagem de passagem ao cliente (esclarecimento do Adilson, 10/12/2026):
# "Ok, [nome], seu atendimento agora seguirá com o Alex". Enviada no mesmo
# chat, depois da ficha, quando a qualificação termina.
def msg_passagem(nome=None):
    if nome:
        return ("Ok, %s, seu atendimento agora seguirá com o Alex. Ele vai dar "
                "continuidade a partir daqui e preparar a melhor proposta para "
                "o seu evento. 😊" % nome)
    return ("Ok! Seu atendimento agora seguirá com o Alex. Ele vai dar "
            "continuidade a partir daqui e preparar a melhor proposta para "
            "o seu evento. 😊")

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
# Referências financeiras internas — CONFIDENCIAL (seção 6).
# NUNCA aparecem em mensagens ao cliente. Servem só para a ficha interna.
# Aniversário: base R$ 2.000 (inclui os 3 da base) + R$ 300 por músico adicional.
# Casamento:  base R$ 2.000 (inclui os 3 da base) + R$ 400 por músico adicional.
# ---------------------------------------------------------------------------
def referencia_cache(tipo_evento, integrantes):
    """Referência interna de cachê. Retorna None quando não há referência
    aplicável (ex.: barzinho/prefeitura usam referência por músico, não
    preço final; demais tipos exigem negociação do produtor)."""
    if not integrantes or integrantes < 3 or integrantes > 7:
        return None
    if tipo_evento == "aniversario":
        return 2000 + 300 * (integrantes - 3)
    if tipo_evento == "casamento":
        return 2000 + 400 * (integrantes - 3)
    return None


def referencia_por_musico(tipo_evento, integrantes):
    """Referência por músico (não é preço final) — barzinho R$ 200, prefeitura
    R$ 600 por músico. Retorna None para os demais tipos."""
    if not integrantes:
        return None
    if tipo_evento == "bar":
        return 200 * integrantes
    if tipo_evento == "prefeitura":
        return 600 * integrantes
    return None


# Custos operacionais históricos (out/2026, CONFIDENCIAL — seção 6).
CUSTOS_OPERACIONAIS = {
    "baterista": 300,
    "tecladista": 300,
    "guitarrista": 200,  # condição alternativa: 150
    "combustivel_medio": 60,
}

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
    a formação (etapa 11), que define o valor final registrado na ficha."""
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


def recomendar_formacao(estilos, integrantes, indeciso=False):
    """Devolve (mensagens_de_recomendacao, instrumentos_sugeridos)."""
    msgs, sugestoes = [], []
    if indeciso and not integrantes:
        msgs.append(MSG_FORMACAO_RECOMENDA_4)
        return msgs, ["guitarra"]  # 4 integrantes = base + 1 (guitarra, 1º acréscimo)
    estilos = estilos or []
    if ("sertanejo" in estilos or "forró" in estilos) and "sanfona" not in (sugestoes or []):
        msgs.append(MSG_FORMACAO_SANFONA)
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
    {"id": "V7", "url": "https://www.instagram.com/reel/DS7gBPsEUFL/",
     "descricao": "Retrospectiva 2025 (31/12/2025)",
     "perfis": ["institucional", "portfolio_geral"]},
]

# Perfil do cliente -> perfis de vídeo (seção 5, etapa 12).
MAPA_VIDEOS = {
    "casamento": ["institucional", "banda_completa"],
    "aniversario": ["festa_particular", "quinze_anos"],
    "corporativo": ["corporativo", "confraternizacao"],
    "confraternizacao": ["confraternizacao", "corporativo"],
    "sertanejo": ["banda_completa", "institucional"],
    "forro": ["forro", "sao_joao"],
    "banda_completa": ["banda_completa"],
    "formacao_compacta": ["festa_particular", "institucional"],
}


def selecionar_videos(tipo_evento, estilos, integrantes):
    """Seleciona exclusivamente vídeos reais e aprovados, conforme o perfil.
    Nunca apresenta uma formação diferente como se fosse a contratada.
    Prioridade: perfil do tipo de evento, depois estilos, depois formação.
    Dentro de um perfil, prefere o vídeo cujo perfil principal é esse."""
    grupos = []
    if tipo_evento in MAPA_VIDEOS:
        grupos.append(MAPA_VIDEOS[tipo_evento])
    for estilo in (estilos or []):
        chave = {"sertanejo": "sertanejo", "forró": "forro"}.get(estilo, estilo)
        if chave in MAPA_VIDEOS:
            grupos.append(MAPA_VIDEOS[chave])
    if integrantes and integrantes >= 6:
        grupos.append(MAPA_VIDEOS["banda_completa"])
    if integrantes and integrantes <= 4:
        grupos.append(MAPA_VIDEOS["formacao_compacta"])
    escolhidos, vistos = [], set()

    def _buscar(perfil):
        for v in VIDEOS:
            if v["id"] not in vistos and v["perfis"][0] == perfil:
                return v
        for v in VIDEOS:
            if v["id"] not in vistos and perfil in v["perfis"]:
                return v
        return None

    for grupo in grupos:
        for perfil in grupo:
            if len(escolhidos) >= 3:
                break
            v = _buscar(perfil)
            if v:
                escolhidos.append(v)
                vistos.add(v["id"])
        if len(escolhidos) >= 3:
            break
    if not escolhidos:
        escolhidos = [v for v in VIDEOS if "institucional" in v["perfis"]]
    return escolhidos[:3]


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
    ("confraternizacao", ["confraternização", "confraternizacao", "confraterniza"]),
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


def extrair(texto, referencia=None):
    """Extrai os campos que o cliente informou. Não inventa nada: só registra
    o que foi detectado no texto."""
    t = _normalizar(texto)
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
            d = datetime(ano, int(m.group(2)), int(m.group(1)))
            if d < ref:
                d = datetime(ano + 1, int(m.group(2)), int(m.group(1)))
            out["data"] = d.strftime("%d/%m/%Y")
        else:
            m = re.search(r"(\d{1,2})\s+de\s+([a-zç]+)(?:\s+de\s+(\d{4}))?", t)
            if m and m.group(2) in MESES:
                ano = int(m.group(3)) if m.group(3) else ref.year
                out["data"] = "%02d/%02d/%04d" % (int(m.group(1)), MESES[m.group(2)], ano)
            else:
                for nome, dow in DIAS_SEMANA.items():
                    if nome in t:
                        delta = (dow - ref.weekday()) % 7
                        if "que vem" in t or "próximo" in t or "proximo" in t:
                            delta = delta + 7 if delta == 0 else delta
                        elif delta == 0:
                            delta = 7
                        d = ref + timedelta(days=delta)
                        out["data"] = d.strftime("%d/%m/%Y")
                        break
    if "ainda não sei" in t or "não sei a data" in t or "sem data" in t:
        out["data_indefinida"] = True

    # --- horário (não confundir com duração: "2 horas de show" não é horário) ---
    m = re.search(r"(\d{1,2}):(\d{2})", t)
    if m:
        out["horario"] = "%02d:%02d" % (int(m.group(1)), int(m.group(2)))
    else:
        m = re.search(r"(?:às|as)\s*(\d{1,2})\s*h(?:\s*(\d{2}))?", t)
        if m:
            out["horario"] = "%02d:%02d" % (
                int(m.group(1)), int(m.group(2)) if m.group(2) else 0)
        else:
            m = re.search(r"às\s+(\d{1,2})\s+horas?\b", t)
            if m:
                out["horario"] = "%02d:00" % int(m.group(1))

    # --- duração (procurar todas as ocorrências: "20h" é horário, não duração) ---
    for m in re.finditer(
            r"(\d+(?:[,.]\d+)?)\s*(?:horas|hora|h)\b\s*(?:e\s*(?:meia|30|minutos?))?", t):
        val = float(m.group(1).replace(",", "."))
        if "meia" in m.group(0) or "30" in m.group(0):
            val += 0.5
        if 1 <= val <= 3:
            out["duracao"] = "%s hora(s)" % (
                str(val).replace(".0", "").replace(".5", " e meia"))
            break
    # RENATA V2 — duração acima de 3h: não confirmar; registrar pendência.
    # Só vale "N horas" por extenso (não "20h", que é horário). Ignora
    # valores precedidos de "às"/"as" ("às 20 horas" é horário).
    if "duracao" not in out:
        for m in re.finditer(r"(\d+(?:[,.]\d+)?)\s*horas?\b", t):
            antes = t[max(0, m.start() - 4):m.start()]
            if antes.strip().endswith(("às", "as")):
                continue
            val = float(m.group(1).replace(",", "."))
            if val > 3 and val <= 12:
                out["duracao_acima"] = "%s horas" % (
                    str(val).replace(".0", ""))
                break

    # --- tipo de evento ---
    # RENATA V2 — natureza ambígua: dois tipos possíveis ("aniversário ou
    # casamento?") não definem o tipo; registra tipo_ambiguo e deixa o
    # fluxo perguntar explicitamente (MSG_TIPO). "Aniversário de 15 anos"
    # é quinze_anos, não ambiguidade com aniversário.
    tipos_encontrados = []
    for tipo, kws in TIPOS_KEYWORDS:
        if any(k in t for k in kws):
            tipos_encontrados.append(tipo)
    if "quinze_anos" in tipos_encontrados and "aniversario" in tipos_encontrados:
        tipos_encontrados.remove("aniversario")
    if len(tipos_encontrados) >= 2:
        out["tipo_ambiguo"] = True
        out["tipos_possiveis"] = tipos_encontrados
    elif tipos_encontrados:
        out["tipo_evento"] = tipos_encontrados[0]

    # --- som no local ---
    if re.search(r"não tem (estrutura de )?som|sem som|não temos som", t):
        out["som_no_local"] = "nao"
    elif re.search(r"tem (estrutura de )?som|temos som|já tem som|ja tem som", t):
        out["som_no_local"] = "sim"
    elif re.search(r"não sei (se tem|se o local tem)|não sei.*som", t):
        out["som_no_local"] = "nao_sabe"

    # --- ambiente ---
    if "parcialmente aberto" in t or "parcial" in t:
        out["ambiente"] = "parcial"
    elif "aberto" in t:
        out["ambiente"] = "aberto"
    elif "fechado" in t:
        out["ambiente"] = "fechado"

    # --- público ---
    m = re.search(r"(\d+)\s*(pessoas|convidados|gente)", t)
    if m:
        out["publico"] = int(m.group(1))

    # --- estilos ---
    estilos = []
    for e in ESTILOS_KEYWORDS:
        if e in t:
            estilos.append("forró" if e == "forro" else ("axé" if e == "axe" else e))
    if estilos:
        out["estilos"] = estilos

    # --- formação: nº de integrantes / instrumentos ---
    m = re.search(r"(\d+)\s*integrantes", t)
    if m:
        out["integrantes"] = int(m.group(1))
    elif "trio" in t or "3 músicos" in t or "tres musicos" in t:
        out["integrantes"] = 3
    elif "quarteto" in t or "4 músicos" in t or "quatro integrantes" in t:
        out["integrantes"] = 4
    elif "banda completa" in t or "7 integrantes" in t:
        out["integrantes"] = 7
    elif "formação compacta" in t or "formacao compacta" in t:
        out["integrantes"] = 3
    instr = [i for i in INSTRUMENTOS_KEYWORDS if i in t]
    if instr:
        out["instrumentos_adicionais"] = [
            "percussão" if i == "percussao" else i for i in instr]

    # --- local: cidade / bairro / espaço (usa o texto original, com
    # maiúsculas, para não confundir "tem som" com cidade nem "no bairro"
    # com o nome do espaço) ---
    orig = texto or ""
    m = re.search(r"\b[Ee]m\s+([A-ZÀ-Ú][a-zà-ú]+(?:\s+[A-ZÀ-Ú][a-zà-ú]+)?)", orig)
    if m:
        out["cidade"] = m.group(1).strip()
    m = re.search(r"\b[Bb]airro\s+([A-ZÀ-Ú][a-zà-ú]+(?:\s+[A-ZÀ-Ú][a-zà-ú]+)?)", orig)
    if m:
        out["bairro"] = m.group(1).strip()
    m = re.search(
        r"\b(?:no|na)\s+((?:salão|espaço|sítio|sitio|buffet|clube|igreja|hotel|"
        r"restaurante|chácara|chacara|condomínio|condominio|casa de festas?)\s+"
        r"[A-ZÀ-Úa-zà-ú ]+?)(?:,|\.|$)", orig, re.IGNORECASE)
    if m:
        out["local"] = m.group(1).strip().title()
    else:
        candidatos = re.findall(
            r"\b(?:no|na)\s+([A-ZÀ-Ú][a-zà-ú]+(?:\s+[A-ZÀ-Ú][a-zà-ú]+)?)", orig)
        candidatos = [c for c in candidatos
                      if not c.lower().startswith("bairro")]
        if candidatos:
            out["local"] = candidatos[-1].strip()

    # --- nome do cliente ---
    m = re.search(r"meu nome é ([a-zà-ú ]+?)(?:,|\.|$)", t)
    if m:
        out["nome"] = m.group(1).strip().title()
    else:
        m = re.search(r"\bsou (?:o|a) ([a-zà-ú]+)", t)
        if m:
            out["nome"] = m.group(1).strip().title()

    # --- já conhece? ---
    if re.search(r"já conheço|ja conheco|conheço vocês|conheco voces|conheço o trabalho", t):
        out["ja_conhece"] = True
    elif re.search(r"não conheço|nao conheco|conhecendo agora|não conhecia", t):
        out["ja_conhece"] = False

    # --- intenções especiais ---
    if re.search(r"desconto|abaixar o preço|preço menor|valor menor", t):
        out["pede_desconto"] = True
    if re.search(r"atendimento humano|falar com (uma )?pessoa|falar com alguém|falar com alguem|quero falar com o alex|falar com o produtor", t):
        out["pede_humano"] = True
    if re.search(r"desisti|não quero mais|nao quero mais|cancela|não vou contratar|nao vou contratar|deixa pra lá|deixa pra la", t):
        out["desiste"] = True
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
    if re.search(r"não sei|nao sei|indeciso|indecisa|não tenho ideia|nao tenho ideia", t) and ("formação" in t or "formacao" in t or "integrantes" in t):
        out["indeciso_formacao"] = True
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
    return out


# ---------------------------------------------------------------------------
# Consulta de disponibilidade (seção 5, etapa 04)
# ---------------------------------------------------------------------------
def consultar_disponibilidade(data, eventos=None, agenda_ok=True):
    """data: 'DD/MM/AAAA'. eventos: lista de compromissos na data (cada um com
    'titulo', 'inicio', 'fim', 'local'). agenda_ok=False simula agenda
    inacessível. NUNCA confirma disponibilidade nem reserva data."""
    if not agenda_ok:
        return {"situacao": "sem_acesso", "mensagem": MSG_DISP_SEM_AGENDA,
                "eventos": [], "conflito": None}
    eventos = eventos or []
    if not eventos:
        return {"situacao": "livre", "mensagem": MSG_DISP_LIVRE,
                "eventos": [], "conflito": None}
    desc = "; ".join(
        "%s (%s–%s, %s)" % (e.get("titulo", "?"), e.get("inicio", "?"),
                            e.get("fim", "?"), e.get("local", "local não informado"))
        for e in eventos)
    return {"situacao": "conflito", "mensagem": MSG_DISP_CONFLITO,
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
    - para_chat=False (padrão): ficha INTERNA completa, com a referência
      interna de cachê (CONFIDENCIAL) — fica registrada no estado, NUNCA vai
      para o chat do cliente.
    - para_chat=True: versão postada NO MESMO CHAT do cliente para o Alex ler
      (esclarecimento do Adilson, 10/12/2026). É idêntica, EXCETO pela linha
      da referência interna de cachê, que é omitida — o cliente não pode ver
      valores internos.
    - oportunidade: dict (ou id) da oportunidade a fichar. Padrão: a
      oportunidade ativa do contato (RENATA V2 — memória por evento). Os
      campos do evento da oportunidade indicada sobrepõem os do estado."""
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
    ref = referencia_cache(eff.get("tipo_evento"), eff.get("integrantes"))
    ref_musico = referencia_por_musico(eff.get("tipo_evento"),
                                       eff.get("integrantes"))
    if para_chat:
        ref_txt = "(interna — ver ficha registrada)"
    else:
        ref_txt = "—"
        if ref is not None:
            ref_txt = "R$ %s (referência interna, %s, %s integrantes — NÃO enviar ao cliente)" % (
                "{:,.2f}".format(ref).replace(",", "X").replace(".", ",").replace("X", "."),
                eff.get("tipo_evento"), eff.get("integrantes"))
        elif ref_musico is not None:
            ref_txt = "R$ %s (referência por músico — NÃO é preço final, NÃO enviar ao cliente)" % (
                "{:,.2f}".format(ref_musico).replace(",", "X").replace(".", ",").replace("X", "."))
    som = eff.get("avaliacao_som") or {}
    return (
        "🎤 NOVO LEAD — DI FERNANDEZ\n"
        "DADOS DO CLIENTE — Nome: %(nome)s / WhatsApp: %(contato)s / Origem: %(origem)s / "
        "Já conhece o artista: %(conhece)s\n"
        "DADOS DO EVENTO — Tipo: %(tipo)s / Data: %(data)s / Cidade: %(cidade)s / "
        "Bairro: %(bairro)s / Local: %(local)s / Horário previsto: %(horario)s / "
        "Duração: %(duracao)s / Término previsto: %(termino)s\n"
        "ESTRUTURA — Público estimado: %(publico)s / Ambiente: %(ambiente)s / "
        "Som no local: %(som)s / Necessidade de terceirização: %(terceirizacao)s\n"
        "SHOW — Estilos solicitados: %(estilos)s / Quantidade de integrantes: %(integrantes)s / "
        "Instrumentos adicionais: %(instrumentos)s / Vídeos enviados: %(videos)s\n"
        "AVALIAÇÃO INTERNA — Situação na agenda: %(agenda)s / Possível conflito: %(conflito)s / "
        "Referência interna de cachê: %(ref)s / Informações pendentes: %(pendencias)s / "
        "Observações: %(obs)s\n"
        "STATUS: Aguardando produtor Alex."
    ) % {
        "nome": eff.get("nome") or "não informado",
        "contato": eff.get("contato") or "não informado",
        "origem": eff.get("origem") or "não informada",
        "conhece": ("sim" if eff.get("ja_conhece") else
                    ("não" if eff.get("ja_conhece") is False else "não informado")),
        "tipo": eff.get("tipo_evento") or "não informado",
        "data": eff.get("data") or ("indefinida" if eff.get("data_indefinida") else "não informada"),
        "cidade": eff.get("cidade") or "não informada",
        "bairro": eff.get("bairro") or "não informado",
        "local": eff.get("local") or "não informado",
        "horario": eff.get("horario") or "não informado",
        "duracao": eff.get("duracao") or "não informada",
        "termino": eff.get("termino") or "não informado",
        "publico": eff.get("publico") or "não informado",
        "ambiente": eff.get("ambiente") or "não informado",
        "som": eff.get("som_no_local") or "não informado",
        "terceirizacao": som.get("acao") or "não avaliada",
        "estilos": ", ".join(eff.get("estilos") or []) or "não informados",
        "integrantes": eff.get("integrantes") or "não definida",
        "instrumentos": ", ".join(eff.get("instrumentos_adicionais") or []) or "nenhum",
        "videos": ", ".join(v["id"] for v in eff.get("videos_enviados") or []) or "nenhum",
        "agenda": eff.get("situacao_agenda") or "não consultada",
        "conflito": eff.get("conflito") or "nenhum",
        "ref": ref_txt,
        "pendencias": ", ".join(eff.get("pendencias") or []) or "nenhuma",
        "obs": eff.get("observacoes") or "—",
    }


# ---------------------------------------------------------------------------
# Travas comerciais (RENATA V2) — nenhum preço vaza para o cliente
# ---------------------------------------------------------------------------
# Mesma base da lista PREÇOS_PROIBIDOS de testar_cenarios.py, mais o padrão
# genérico de valor monetário. A ficha INTERNA pode conter R$ — ela nunca
# passa por aqui (só as mensagens ao cliente passam por validar_saida).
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
                "local", "horario", "duracao", "termino", "som_no_local",
                "ambiente", "publico", "estilos", "integrantes",
                "instrumentos_adicionais", "situacao_agenda", "conflito"]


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
    }
    for k, v in padroes.items():
        if k not in est:
            est[k] = v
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
              "horario", "local", "cidade", "bairro", "publico", "estilos",
              "integrantes", "som_no_local", "ambiente", "duracao", "nome")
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
        "contato": contato, "nome": None, "origem": None, "status": "01",
        "etapa": 1, "ja_conhece": None, "data": None, "data_indefinida": False,
        "situacao_agenda": None, "conflito": None, "cidade": None,
        "bairro": None, "local": None, "horario": None, "duracao": None,
        "termino": None, "tipo_evento": None, "som_no_local": None,
        "ambiente": None, "publico": None, "estilos": [], "integrantes": None,
        "instrumentos_adicionais": [], "videos_enviados": [],
        "avaliacao_som": None, "som_mensagem_enviada": False,
        "pendencias": [], "observacoes": None,
        "humano_ativo": False, "processados": [], "historico": [],
        "followup_estagio": 0, "ultima_atividade": None,
        "followup_suspenso": False, "ficha": None, "ficha_chat": None,
        "encaminhado_alex": False,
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


class Renata:
    """Simulador do atendimento. `agenda` é um dict data->lista de eventos
    (injeção para testes) ou None (usa a integração real com o Google Agenda
    quando a data é informada). `ativacao_em` é a marca d'água de ativação:
    mensagens recebidas antes dela são ignoradas (proteção das conversas
    existentes — a automação só atende mensagens novas e retoma atendimentos
    que ela mesma iniciou)."""

    def __init__(self, diretorio_estado=None, agenda=None, agenda_ok=True,
                 ativacao_em=None, reengagement_dias_sem_contato=None):
        self.contatos = {}
        self.diretorio_estado = diretorio_estado
        self.agenda = agenda  # dict {"DD/MM/AAAA": [eventos]} ou None
        self.agenda_ok = agenda_ok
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
        if diretorio_estado:
            try:
                from renata_store import RenataStore
            except ImportError:  # importado de outro diretório
                import sys as _sys
                _sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                from renata_store import RenataStore
            os.makedirs(diretorio_estado, exist_ok=True)
            self.store = RenataStore(
                db_path=os.path.join(diretorio_estado, "renata.db"))
            if not self.store.list_contacts():
                self.store.migrate_from_json(diretorio_estado)
            for contato in self.store.list_contacts():
                est = self.store.load_contact(contato)
                if est:
                    self.contatos[contato] = _completar_estado(est)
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
        agora = datetime.now()
        for est in self.contatos.values():
            self._sincronizar_estado_atendimento(est)
            self._sincronizar_estado_comercial(est, agora)
        if self.store is not None:
            for contato, est in self.contatos.items():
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
        """Cria uma oportunidade (SQLite + lista em memória) e a torna ativa."""
        if self.store is not None:
            nid = self.store.save_oportunidade(
                est["contato"], dados, status="aberta")
        else:
            nid = max([o.get("id", 0) for o in est.get("oportunidades") or []],
                      default=0) + 1
        opp = {"id": nid, "status": "aberta"}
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
        opp = self._criar_oportunidade(est, dados)
        est["observacoes"] = ((est.get("observacoes") or "") +
            " Novo evento identificado (tipo/data diferentes) — nova "
            "oportunidade criada; anterior preservada.").strip()
        return opp

    # -- consulta de agenda -------------------------------------------------
    def _consultar(self, data):
        if self.agenda is not None:
            eventos = self.agenda.get(data, [])
            return consultar_disponibilidade(data, eventos, self.agenda_ok)
        eventos, ok = consultar_agenda_google(data)
        return consultar_disponibilidade(data, eventos, ok)

    # -- entrada ------------------------------------------------------------
    def processar(self, contato, mensagem_id, texto, agora=None):
        """Ponto único de entrada (RENATA V2): dedupe no SQLite (defesa em
        profundidade — o estado em memória já dedupa) e caminho único de
        saída por validar_saida(), para nenhum preço vazar ao cliente."""
        if self.store is not None and mensagem_id:
            try:
                if self.store.is_processed(mensagem_id):
                    est = self._estado(contato)
                    return {"acao": "ignorar_duplicada", "mensagens": [],
                            "estado": est}
            except Exception:
                pass
        res = self._processar_interno(contato, mensagem_id, texto, agora=agora)
        if res.get("mensagens"):
            res["mensagens"] = validar_saida(
                res["mensagens"], res.get("estado") or {})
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

    def _processar_interno(self, contato, mensagem_id, texto, agora=None):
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
        est["historico"].append({"de": "cliente", "texto": texto,
                                 "em": agora.isoformat()})
        # A última atividade ANTERIOR a esta mensagem (o reengagement por
        # tempo compara com ela — depois desta linha ela já é "agora").
        ultima_anterior = est.get("ultima_atividade")
        est["ultima_atividade"] = agora.isoformat()

        info = extrair(texto, referencia=agora)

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
        if info.get("desiste"):
            est["status"] = "09"
            # Jornada comercial V2: motivo da perda só com evidência textual
            # de preço (conservador — sem evidência, "outro").
            est["motivo_perda"] = _motivo_perda_por_texto(texto)
            est["followup_suspenso"] = True
            est["etapa"] = 99
            self._atualizar_oportunidade_ativa(est, status="cancelada")
            self.salvar()
            return {"acao": "encerrar_desistencia", "mensagens": [],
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
                    "mensagens": [MSG_DESCONTO], "estado": est}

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

        # RENATA V2 — modelo por intenção: novo evento (data E tipo
        # diferentes da oportunidade ativa) abre uma nova oportunidade sem
        # apagar a anterior; correção do mesmo evento atualiza e revalida
        # os dependentes (data → reconsultar agenda; público/ambiente/som/
        # formação/tipo → reavaliar som).
        mudancas = []
        if self._detectar_novo_evento(est, info):
            self._criar_nova_oportunidade(est, info)
        else:
            if info.get("data") and est.get("data") \
                    and info["data"] != est["data"]:
                mudancas.append("data de %s para %s" % (est["data"], info["data"]))
                est["situacao_agenda"] = None
                est["conflito"] = None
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

        # Atualiza os campos com o que foi informado (sem sobrescrever o que
        # já existe com vazio).
        for campo in ("nome", "data", "cidade", "bairro", "local", "horario", "duracao",
                      "tipo_evento", "som_no_local", "ambiente", "publico",
                      "integrantes"):
            if info.get(campo) is not None:
                est[campo] = info[campo]
        if info.get("data_indefinida"):
            est["data_indefinida"] = True
        if info.get("ja_conhece") is not None:
            est["ja_conhece"] = info["ja_conhece"]
        if info.get("estilos"):
            est["estilos"] = list(dict.fromkeys(est["estilos"] + info["estilos"]))
        if info.get("instrumentos_adicionais"):
            est["instrumentos_adicionais"] = list(dict.fromkeys(
                est["instrumentos_adicionais"] + info["instrumentos_adicionais"]))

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
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["duração acima de 3h (%s) — encaminhar exceção ao Alex"
                 % info["duracao_acima"]]))
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Cliente pediu %s de show (acima de 3h) — não confirmado."
                % info["duracao_acima"]).strip()
        if est.get("integrantes") and est["integrantes"] < 3:
            est["formacao_pendente_validacao"] = True
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["formação abaixo do trio — validar com produtor"]))
            est["observacoes"] = ((est.get("observacoes") or "") +
                " Formação de %d integrante(s) (abaixo do trio) — validar "
                "com produtor; formação não confirmada."
                % est["integrantes"]).strip()

        # Espelha o evento na oportunidade ativa (memória por evento).
        self._atualizar_oportunidade_ativa(est)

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
            if not _tem_info_util(info):
                self.salvar()
                msgs_rec = [MSG_RECEPCAO]
                if msg_preco_repetido:
                    msgs_rec.append(MSG_CONFIDENCIAL)
                return {"acao": "recepcao", "mensagens": msgs_rec,
                        "estado": est}
            msgs_iniciais = [MSG_RECEPCAO]

        # Avança pelas etapas, pulando as já respondidas (não repetir perguntas).
        msgs = msgs_iniciais
        if msg_preco_repetido:
            msgs.append(MSG_CONFIDENCIAL)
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
                if est["data"] is None and not est["data_indefinida"]:
                    msgs.append(MSG_DATA)
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "perguntar_data", "mensagens": msgs,
                            "estado": est}
                est["etapa"] = 4
            elif etapa == 4:  # disponibilidade
                if est["data"] and not est["data_indefinida"]:
                    resultado = self._consultar(est["data"])
                    est["situacao_agenda"] = resultado["situacao"]
                    est["conflito"] = resultado.get("conflito")
                    msgs.append(resultado["mensagem"])
                    if resultado["situacao"] == "conflito":
                        est["pendencias"] = list(dict.fromkeys(
                            (est.get("pendencias") or []) +
                            ["conflito de data — decisão do Adilson"]))
                    else:
                        # RENATA V2 — data mudou e não há mais conflito:
                        # a pendência antiga não vale para a nova data.
                        est["pendencias"] = [
                            p for p in (est.get("pendencias") or [])
                            if "conflito de data" not in p]
                est["etapa"] = 5
            elif etapa == 5:  # localização
                if not est["cidade"] and not est["local"]:
                    msgs.append(MSG_LOCAL)
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "perguntar_local", "mensagens": msgs,
                            "estado": est}
                est["etapa"] = 6
            elif etapa == 6:  # horário
                if not est["horario"]:
                    msgs.append(MSG_HORARIO)
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "perguntar_horario", "mensagens": msgs,
                            "estado": est}
                est["etapa"] = 7
            elif etapa == 7:  # duração
                if not est["duracao"]:
                    msgs.append(MSG_DURACAO + " " + MSG_DURACAO_OPCOES)
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "perguntar_duracao", "mensagens": msgs,
                            "estado": est}
                est["etapa"] = 8
            elif etapa == 8:  # tipo de evento
                if not est["tipo_evento"]:
                    # RENATA V2 — sem tipo claro após 2 tentativas, registra
                    # a ambiguidade e pergunta explicitamente a ocasião.
                    est["tentativas_tipo"] = est.get("tentativas_tipo", 0) + 1
                    if est["tentativas_tipo"] >= 2:
                        est["pendencias"] = list(dict.fromkeys(
                            (est.get("pendencias") or []) +
                            ["tipo de evento não definido após 2 tentativas"
                             " — confirmar ocasião"]))
                    msgs.append(MSG_TIPO)
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "perguntar_tipo", "mensagens": msgs,
                            "estado": est}
                est["etapa"] = 9
            elif etapa == 9:  # som
                if est["som_no_local"] is None:
                    msgs.append(MSG_SOM)
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "perguntar_som", "mensagens": msgs,
                            "estado": est}
                if est["som_no_local"] in ("nao", "nao_sabe"):
                    if not est["ambiente"]:
                        msgs.append(MSG_AMBIENTE)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_ambiente", "mensagens": msgs,
                                "estado": est}
                    if est["publico"] is None:
                        msgs.append(MSG_PUBLICO)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_publico", "mensagens": msgs,
                                "estado": est}
                avaliacao = avaliar_som(est["tipo_evento"], est["integrantes"],
                                        est["ambiente"], est["publico"],
                                        est["som_no_local"])
                est["avaliacao_som"] = avaliacao
                if avaliacao["mensagem"]:
                    msgs.append(avaliacao["mensagem"])
                    est["som_mensagem_enviada"] = True
                est["etapa"] = 10
            elif etapa == 10:  # repertório
                if not est["estilos"]:
                    msgs.append(MSG_REPERTORIO)
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "perguntar_repertorio", "mensagens": msgs,
                            "estado": est}
                est["etapa"] = 11
            elif etapa == 11:  # formação
                if not est["integrantes"] and not est["instrumentos_adicionais"]:
                    if info.get("indeciso_formacao"):
                        rec, _ = recomendar_formacao(est["estilos"], None,
                                                     indeciso=True)
                        msgs.extend(rec)
                        est["integrantes"] = 4
                        est["instrumentos_adicionais"] = ["guitarra"]
                        est["etapa"] = 12
                        continue
                    msgs.append(MSG_FORMACAO)
                    est["status"] = "03"
                    self.salvar()
                    return {"acao": "perguntar_formacao", "mensagens": msgs,
                            "estado": est}
                # Recomendações conforme estilos (sanfona p/ sertanejo/forró).
                rec, sug = recomendar_formacao(
                    est["estilos"], est["integrantes"])
                if rec and "sanfona" not in est["instrumentos_adicionais"]:
                    msgs.extend(rec)
                    est["instrumentos_adicionais"] = list(dict.fromkeys(
                        est["instrumentos_adicionais"] + sug))
                # Reavaliação do som agora que a formação é conhecida: a
                # decisão do som compacto depende do nº de integrantes, que
                # só foi definido aqui (etapa 11). Se a avaliação final pedir
                # estrutura maior e a mensagem ainda não foi enviada, envia
                # agora (uma só vez).
                reaval = avaliar_som(est["tipo_evento"], est["integrantes"],
                                     est["ambiente"], est["publico"],
                                     est["som_no_local"])
                est["avaliacao_som"] = reaval
                if reaval["mensagem"] and not est.get("som_mensagem_enviada"):
                    msgs.append(reaval["mensagem"])
                    est["som_mensagem_enviada"] = True
                est["etapa"] = 12
            elif etapa == 12:  # vídeos
                # RENATA V2 — se o fluxo voltou (ex.: mudança de público
                # reavaliou o som), não reenviar os vídeos de novo.
                if not est.get("videos_enviados"):
                    videos = selecionar_videos(est["tipo_evento"], est["estilos"],
                                               est["integrantes"])
                    est["videos_enviados"] = videos
                    msgs.append(MSG_VIDEOS)
                    for v in videos:
                        msgs.append("🎬 %s\n%s" % (v["descricao"], v["url"]))
                est["etapa"] = 13
            elif etapa == 13:  # encaminhamento ao produtor (mesmo chat)
                # Modelo do Adilson (10/12/2026): brow e Alex usam o MESMO
                # WhatsApp Business. A Renata posta a ficha NO MESMO CHAT do
                # cliente (para o Alex ler ao abrir a conversa) e envia a
                # mensagem de passagem ao cliente; depois a automação suspende.
                msgs.append(MSG_ENCAMINHAMENTO)
                ficha_chat = gerar_ficha(est, para_chat=True)
                est["ficha_chat"] = ficha_chat
                msgs.append(ficha_chat)
                msgs.append(msg_passagem(est.get("nome")))
                est["status"] = "05"
                est["etapa"] = 14
                est["encaminhado_alex"] = True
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
        comerciais = ["aniversário", "aniversario", "casamento", "contratar",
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
        self.salvar()
        return saidas

    # -- controle humano -----------------------------------------------------
    def assumir_humano(self, contato):
        est = self._estado(contato)
        est["humano_ativo"] = True
        self.salvar()
        return est

    def liberar_humano(self, contato):
        est = self._estado(contato)
        est["humano_ativo"] = False
        self.salvar()
        return est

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
