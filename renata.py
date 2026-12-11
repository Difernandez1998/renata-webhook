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
    "Di Fernandez! Como posso ajudar você a planejar seu evento?"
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


def msg_recepcao(nome=None, perfil=None, saudacao=None):
    if perfil == "formal":
        saud = saudacao or "Olá"
        voc = (", %s" % nome) if nome else ""
        return (
            "%s%s! Tudo bem? Prazer, sou a Renata, assistente virtual da "
            "equipe do Di Fernandez! Será um prazer atender vocês. Como "
            "posso ajudar com o seu evento?" % (saud, voc))
    if nome:
        return (
            "Oii, %s! Tudo bem? 😊 Prazer, sou a Renata, assistente virtual "
            "da equipe do Di Fernandez! Como posso ajudar você a planejar "
            "seu evento?" % nome)
    return MSG_RECEPCAO
# RENATA V2.1 (marketing, 11/12/2026): saudação CURTA. O texto anterior
# ("...Você já conhece o trabalho do Di ou está conhecendo agora?") está
# superado — a qualificação NÃO depende mais da resposta "conhece o Di?".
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
MSG_AGENDA_PENDENTE = (
    "Anotado! Vamos seguir com as informações do seu evento. 😊"
)
MSG_LOCAL = "Qual o endereço do seu evento?"
# RENATA V2.1 — cidade/bairro ANTES do endereço completo (fluxo 13 passos).
MSG_CIDADE_BAIRRO = "Em qual cidade e bairro será o evento?"
# RENATA V2.1 — endereço completo: pedido SÓ depois de cidade/bairro e é
# OPCIONAL (se o cliente não souber, marca INDEFINIDO_PELO_CLIENTE e avança).
MSG_ENDERECO = "E qual é o endereço completo do local?"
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

# RENATA V2.1 — reformulações do anti-loop global: a 2ª pergunta sobre um
# campo NUNCA repete o texto idêntico; usa os dados já fornecidos.
MSG_DATA_REFORM = "Só pra eu anotar certinho: qual é a data do evento?"
MSG_LOCAL_REFORM = (
    "Só pra eu registrar: onde vai ser o evento? Pode me passar o nome do "
    "local ou o endereço 😊"
)
MSG_HORARIO_REFORM = "Só pra eu anotar: a que horas começa o show?"
# RENATA V2.2.2 — esclarecimento de tempo ambíguo ("2h" sem contexto):
# pergunta ao cliente se é o horário ou a duração. %s = o valor dito
# ("2h"). Só é usado quando nenhuma outra pista resolve a ambiguidade.
MSG_TEMPO_ESCLARECER = (
    "Só pra eu confirmar: quando você diz '%s', é o horário que o show "
    "começa ou a duração do show? Pode me dizer 'horário' ou 'duração'?"
)
MSG_DURACAO_REFORM = (
    "Só pra confirmar: quanto tempo de show vocês estão pensando? As opções "
    "são 1 hora, 1 hora e 30 minutos, 2 horas, 2 horas e 30 minutos ou 3 horas."
)
MSG_TIPO_REFORM = (
    "Só pra eu entender melhor: qual vai ser a ocasião do evento? "
    "Aniversário, casamento, confraternização...?"
)
MSG_SOM_REFORM = (
    "Só confirmando: o local já tem estrutura de som, ou a gente precisa levar?"
)
MSG_AMBIENTE_REFORM = (
    "E o ambiente do evento: é aberto, fechado ou parcialmente aberto?"
)
MSG_PUBLICO_REFORM = (
    "Só pra eu ter uma ideia: aproximadamente quantas pessoas vão ao evento?"
)
MSG_REPERTORIO_REFORM = (
    "Me conta: quais estilos musicais vocês mais gostam? Sertanejo, forró, "
    "brega, pagode...?"
)
MSG_FORMACAO_REFORM = (
    "Sobre a formação: vocês preferem uma formação mais compacta ou a banda "
    "completa?"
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

# RENATA V2.1 — mídia (áudio/foto/vídeo/documento): a Renata não interpreta o
# conteúdo; pede o conteúdo por escrito e registra a pendência.
# Texto do áudio APROVADO pelo marketing (11/12/2026) — o mesmo de
# api/webhook.py::MSG_AUDIO_TEXTO. A transcrição automática fica no backlog.
MSG_AUDIO_TEXTO = (
    "Recebi seu áudio! 😊 No momento ainda não consigo ouvir mensagens de "
    "voz. Pode me contar por escrito?"
)


def msg_midia(tipo_midia):
    if (tipo_midia or "").lower() == "audio":
        return MSG_AUDIO_TEXTO
    rotulos = {"imagem": "sua foto", "foto": "sua foto",
               "video": "seu vídeo", "vídeo": "seu vídeo",
               "documento": "seu documento"}
    rotulo = rotulos.get((tipo_midia or "").lower(), "sua mensagem")
    return (
        "Recebi %s! 😊 Para eu registrar certinho as informações do seu "
        "evento, você pode me escrever aqui o que você queria me dizer? "
        "Assim eu consigo encaminhar tudo para o Alex sem perder nenhum "
        "detalhe." % rotulo
    )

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
    return ", %s" % nome if nome else ", meu amigo"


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
        return "Claro! Vou te ajudar com o orçamento. "
    if perfil == "formal":
        return "Claro! Será um prazer ajudar com a proposta. "
    if perfil == "objetivo":
        return ("Perfeito! Vou reunir as informações pro nosso produtor "
                "preparar sua proposta. ")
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
        rotulo = {"aniversario": "do aniversário",
                  "casamento": "do casamento"}.get(tipo, "do evento")
        return (prefixo + "Me conta uma coisinha%s, qual seria a data %s?"
                % (voc, rotulo)), "data"
    if not tipo:
        return (prefixo + "Me conta uma coisinha%s, qual vai ser a ocasião "
                "do evento?" % voc), "tipo_evento"
    if est.get("som_no_local") is None:
        return (prefixo + "Me conta uma coisinha%s, o local já tem estrutura "
                "de som?" % voc), "som_no_local"
    if not est.get("local") and not est.get("cidade"):
        return (prefixo + "Me conta uma coisinha%s, onde vai ser o evento?"
                % voc), "local"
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
})
_LOCAL_EXCLUSOES = (_EM_EXCLUSOES | {
    "local", "evento", "festa", "show", "dia", "mês", "mes", "ano",
    "hora", "horas", "noite", "tarde", "manhã", "manha", "começo",
    "comeco", "início", "inicio", "fim", "meio", "final", "rua",
    "avenida", "av", "travessa", "estrada", "rodovia", "alameda",
    "praça", "praca", "ladeira", "beco", "bairro", "cidade", "endereço",
    "endereco", "aniversário", "aniversario", "casamento", "mundo",
    "ar", "livre",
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
              "e", "a", "o", "de", "do", "da", "dos", "das"}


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
    duracao_acima, tempo_ambiguo ({"valor": N, "unidade": "h"})."""
    out = {}
    consumidos = []

    def _horario_ambguo(h):
        # AM/PM ambíguo no horário "pelado": 0–3h é madrugada (exato);
        # 12–23h é exato; 4–11h pode ser manhã ou noite — APROXIMADO.
        return 4 <= h <= 11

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

    # -- 1. intervalo "das Xh às Yh" / "Xh às Yh" / "Xh-Yh": início + duração.
    m = re.search(
        r"\b(?:das\s+)?(\d{1,2})\s*h?\s+às\s+(\d{1,2})\s*h?\b", t)
    if not m:
        m = re.search(r"\b(\d{1,2})\s*h\s*[-–]\s*(\d{1,2})\s*h\b", t)
    if m:
        h1, h2 = int(m.group(1)), int(m.group(2))
        if 0 <= h1 <= 23 and 0 <= h2 <= 23:
            out["horario"] = "%02d:00" % h1
            delta = (h2 - h1) % 24
            if 1 <= delta <= 3:
                out["duracao"] = _fmt_duracao_horas(delta)
            elif 4 <= delta <= 12:
                out["duracao_acima"] = "%d horas" % delta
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
                r"\b(\d{1,2})\s+"
                r"(da noite|de noite|à noite|da tarde|da manhã|da manha)\b", t)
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
            chave, valor = _duracao_de_valor(val)
            if chave:
                out[chave] = valor
                consumidos.append((m.start(), m.end()))
                break

    # -- 4. tokens "XhYY" / "Nh" ainda livres: decide pelo contexto.
    def _resolver_token(n, minutos=None, meia=False):
        """Decide o que um token livre significa. Retorna
        (chave, valor, aproximado): chave em "horario", "duracao",
        "duracao_acima" ou "ambiguo"."""
        if minutos is not None:
            # "XhYY": como horário é "X:YY"; como duração, XhYY minutos.
            if pergunta == "horario" or (
                    tem_marcador_horario and pergunta != "duracao"):
                return "horario", "%02d:%02d" % (n, minutos), False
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
        if tem_marcador_horario and pergunta != "duracao":
            return "horario", "%02d:00" % n, _horario_ambguo(n)
        if tem_marcador_duracao and pergunta != "horario":
            if 1 <= n <= 3:
                return "duracao", _fmt_duracao_horas(n), False
            if 3 < n <= 12:
                return "duracao_acima", "%d horas" % n, False
            return "ambiguo", None, False
        if pergunta == "horario":
            if 0 <= n <= 23:
                return "horario", "%02d:00" % n, _horario_ambguo(n)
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
                chave, valor, aprox = "horario", "%02d:%02d" % (n, extra), False
            elif extra:
                continue  # "Xh e meia" não é horário
            else:
                chave, valor, aprox = "horario", "%02d:00" % n, \
                    _horario_ambguo(n)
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


def extrair(texto, referencia=None, pergunta=None):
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

    # --- horário e duração (interpretação CONTEXTUAL, RENATA V2.2.2) ---
    # A extração vive em _extrair_tempo(): (a) intenção explícita na
    # mensagem; (b) contexto da última pergunta (`pergunta`); (c) info
    # anterior (tempo_ambiguo, resolvido pelo chamador); (d) regras
    # gerais; (e) esclarecimento (tempo_ambiguo).
    out.update(_extrair_tempo(t, pergunta=pergunta))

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
        if re.search(r"\bumas?\s+%d\b" % out["publico"], t):
            out["publico_aproximado"] = True
    # RENATA V2.1 — linguagem informal: "umas 100" (sem "pessoas") também é
    # público APROXIMADO. Não confundir com horário ("umas 8 da noite") nem
    # com duração ("umas 2 horas"): esses já foram resolvidos acima.
    if "publico" not in out:
        m = re.search(
            r"\bumas?\s+(\d{2,3})\b"
            r"(?!\s*(?:horas?\b|h\b|da noite|de noite|à noite|da tarde|"
            r"da manhã|da manha))", t)
        if m:
            out["publico"] = int(m.group(1))
            out["publico_aproximado"] = True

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
                         "das", "dos"):
                    break
                palavras.append(w)
            cidade = " ".join(palavras[:2])
            if cidade and cidade.split()[0] not in _EM_EXCLUSOES:
                out["cidade"] = cidade.title()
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
        if nome:
            out["local"] = nome.title()
    if "local" not in out:
        candidatos = []
        for cm in re.finditer(
                r"\b(?:no|na)\s+([a-zà-ú]+(?:\s+[a-zà-ú]+){0,2})", t):
            cand = _limpar_local(cm.group(1))
            # "no bairro X" / "na cidade X" não é nome de estabelecimento:
            # descarta o candidato inteiro (o bairro/cidade já tem regex
            # próprio acima).
            if not cand or cand.split()[0] in ("bairro", "cidade"):
                continue
            if cand.split()[0] not in _LOCAL_EXCLUSOES:
                candidatos.append(cand)
        if candidatos:
            out["local"] = candidatos[-1].title()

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
    if re.search(r"atendimento humano|falar com (uma )?pessoa|falar com alguém|falar com alguem|falar (direto )?com o alex|chama(r)? o alex|(me )?passa pro alex|falar com o produtor", t):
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

    # RENATA V2.1 — "não sei" por campo: marca o campo como indefinido pelo
    # cliente (INDEFINIDO_PELO_CLIENTE) em vez de travar o atendimento.
    indefinidos = []
    for campo, padrao in _INDEFINIDO_RE:
        if re.search(padrao, t):
            indefinidos.append(campo)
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
    return out


# ---------------------------------------------------------------------------
# Consulta de disponibilidade (seção 5, etapa 04)
# ---------------------------------------------------------------------------
def consultar_disponibilidade(data, eventos=None, agenda_ok=True):
    """data: 'DD/MM/AAAA'. eventos: lista de compromissos na data (cada um com
    'titulo', 'inicio', 'fim', 'local'). agenda_ok=False simula agenda
    inacessível. NUNCA confirma disponibilidade nem reserva data."""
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
        "tipo": eff.get("tipo_evento") or "não informado",
        "data": eff.get("data") or ("indefinida" if eff.get("data_indefinida") else "não informada"),
        "cidade": eff.get("cidade") or "não informada",
        "bairro": eff.get("bairro") or "não informado",
        "local": eff.get("local") or "não informado",
        "endereco": eff.get("endereco") or "não informado",
        "horario": horario_txt,
        "duracao": eff.get("duracao") or "não informada",
        "termino": eff.get("termino") or "não informado",
        "publico": publico_txt,
        "ambiente": eff.get("ambiente") or "não informado",
        "som": eff.get("som_no_local") or "não informado",
        "terceirizacao": som.get("acao") or "não avaliada",
        "estilos": ", ".join(eff.get("estilos") or []) or "não informados",
        "integrantes": eff.get("integrantes") or "não definida",
        "instrumentos": ", ".join(eff.get("instrumentos_adicionais") or []) or "nenhum",
        "videos": ", ".join(v["id"] for v in eff.get("videos_enviados") or []) or "nenhum",
        "agenda": eff.get("situacao_agenda") or "não consultada",
        "conflito": eff.get("conflito") or "nenhum",
        "pendencias": ", ".join(eff.get("pendencias") or []) or "nenhuma",
        "obs": eff.get("observacoes") or "—",
    }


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
                "conflito"]

# RENATA V2.1 — estados por campo (anti-loop + informação parcial).
# NAO_INFORMADO: nada ainda. PARCIAL: informação incompleta/ambígua.
# APROXIMADO: valor estimado pelo cliente ("umas 100", "umas 8 da noite").
# CONFIRMADO: valor exato informado/confirmado. INDEFINIDO_PELO_CLIENTE:
# o cliente disse que não sabe. PENDENTE_HUMANO: 2 perguntas sem avanço —
# a pendência vai para a ficha do Alex, sem travar o atendimento.
CAMPOS_ESTADO = ["nome", "data", "tipo_evento", "cidade", "bairro", "local",
                 "endereco", "horario", "duracao", "publico", "som_no_local",
                 "ambiente", "estilos", "integrantes"]
ROTULOS_CAMPO = {
    "nome": "nome do cliente", "data": "data do evento",
    "tipo_evento": "tipo de evento", "cidade": "cidade", "bairro": "bairro",
    "cidade_bairro": "cidade/bairro", "local": "local do evento",
    "endereco": "endereço completo", "horario": "horário",
    "duracao": "duração", "publico": "público estimado",
    "som_no_local": "estrutura de som", "ambiente": "ambiente",
    "estilos": "estilos musicais", "integrantes": "formação",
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


def _duracao_horas(duracao):
    """Converte a duração registrada ("2 hora(s)", "2 e meia hora(s)") em
    horas (float) para avaliar_disponibilidade(); None sem duração."""
    if not duracao:
        return None
    m = re.search(r"(\d+)(?:\s*e\s*meia)?\s*hora", str(duracao))
    if not m:
        return None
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
              "tipo_ambiguo")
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
    def _consultar(self, data, horario=None, duracao_horas=None):
        """Consulta de disponibilidade V2.1: usa o módulo agenda.py quando
        disponível (avaliar_disponibilidade); senão, o comportamento atual
        (agenda injetada nos testes ou consultar_agenda_google) como
        fallback. Em nenhum caso emite MSG_DISP_SEM_AGENDA."""
        if self.agenda is not None:
            eventos = self.agenda.get(data, [])
            return consultar_disponibilidade(data, eventos, self.agenda_ok)
        try:
            import agenda as _agenda_mod
            eventos, ok = _agenda_mod.consultar_agenda_google(data)
            res = _agenda_mod.avaliar_disponibilidade(
                data, eventos, ok, horario=horario,
                duracao_horas=duracao_horas)
            return {"situacao": res.get("situacao"),
                    "mensagem": res.get("mensagem"),
                    "eventos": res.get("eventos") or [],
                    "conflito": res.get("conflito")}
        except Exception:
            pass
        eventos, ok = consultar_agenda_google(data)
        return consultar_disponibilidade(data, eventos, ok)

    def _aplicar_resultado_agenda(self, est, msgs, resultado):
        """Registra o resultado da consulta no estado, anexa a mensagem (se
        houver) e registra a pendência quando há conflito ou quando a agenda
        está indisponível (PENDENTE_PRODUCAO — sem prometer verificação)."""
        est["situacao_agenda"] = resultado["situacao"]
        est["conflito"] = resultado.get("conflito")
        if resultado.get("mensagem"):
            msgs.append(resultado["mensagem"])
        if resultado["situacao"] == "conflito":
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["conflito de data — decisão do Adilson"]))
        elif resultado["situacao"] in ("PENDENTE_PRODUCAO",
                                       "AGENDA_INDISPONIVEL"):
            est["pendencias"] = list(dict.fromkeys(
                (est.get("pendencias") or []) +
                ["disponibilidade pendente — confirmar com a produção"]))
            est["pendencias"] = [
                p for p in est["pendencias"] if "conflito de data" not in p]
        else:
            # Data livre (ou sem conflito): a pendência antiga não vale.
            est["pendencias"] = [
                p for p in (est.get("pendencias") or [])
                if "conflito de data" not in p]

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
        if est.get("som_no_local") is None \
                and _campo_pendente(est, "som_no_local"):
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
        est["ultima_pergunta"] = campo
        cont = (est.get("perguntas_repetidas") or {}).get(campo, 0)
        if cont == 0:
            est.setdefault("perguntas_repetidas", {})[campo] = 1
            return True, msg_normal
        if cont == 1:
            est["perguntas_repetidas"][campo] = 2
            return True, (msg_reformulada if msg_reformulada is not None
                          else msg_normal)
        self._marcar_pendente_humano(est, campo)
        return False, None

    # -- busca de local (lugares.py, RENATA V2.1) ---------------------------
    # Import lazy (try/except a cada uso): o módulo pode não existir ou
    # estar desabilitado — nesse caso o fluxo segue sem busca, nunca trava.
    def _buscar_local_candidato(self, texto_local):
        try:
            import lugares as _lugares
            resultados = _lugares.buscar_local(texto_local)
        except Exception:
            return None
        if not resultados:
            return None
        return resultados[0]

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

        info = extrair(texto, referencia=agora,
                       pergunta=est.get("ultima_pergunta"))

        # RENATA V2.2.2 — perfil de tom: detectado uma só vez (quando ainda
        # é None), a cada turno, a partir da mensagem e dos dados que ela
        # traz. Uma vez detectado, o perfil é mantido no atendimento.
        if est.get("perfil_tom") is None:
            est["perfil_tom"] = _detectar_perfil(texto, info)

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

        # Atualiza os campos com o que foi informado (sem sobrescrever o que
        # já existe com vazio).
        for campo in ("nome", "data", "cidade", "bairro", "local", "endereco",
                      "horario", "duracao", "tipo_evento", "som_no_local",
                      "ambiente", "publico", "integrantes"):
            if info.get(campo) is not None:
                valor = info[campo]
                # RENATA V2.1 — repetição abreviada do mesmo local ("na
                # balrom" depois de "balrom recepcoes"): é o MESMO local —
                # mantém a forma mais completa, sem sobrescrever.
                if campo == "local" and est.get("local"):
                    atual = est["local"]
                    if atual.lower().startswith(valor.lower()) \
                            or valor.lower().startswith(atual.lower()):
                        valor = (atual if len(atual) >= len(valor)
                                 else valor)
                est[campo] = valor
                # RENATA V2.1 — campo informado: estado CONFIRMADO (ou
                # APROXIMADO quando o valor é estimado) e zera o contador
                # do anti-loop (a pergunta foi respondida).
                if info.get(campo + "_aproximado"):
                    _set_campo_estado(est, campo, "APROXIMADO")
                else:
                    _set_campo_estado(est, campo, "CONFIRMADO")
                est.setdefault("perguntas_repetidas", {})[campo] = 0
                if campo in ("cidade", "bairro"):
                    est["perguntas_repetidas"]["cidade_bairro"] = 0
                # RENATA V2.2.2 — o campo perguntado foi respondido: a
                # pergunta não vale mais para a próxima mensagem.
                if est.get("ultima_pergunta") == campo:
                    est["ultima_pergunta"] = None
        if info.get("data_indefinida"):
            est["data_indefinida"] = True
        if info.get("ja_conhece") is not None:
            est["ja_conhece"] = info["ja_conhece"]
        if info.get("estilos"):
            est["estilos"] = list(dict.fromkeys(est["estilos"] + info["estilos"]))
            _set_campo_estado(est, "estilos", "CONFIRMADO")
            est.setdefault("perguntas_repetidas", {})["estilos"] = 0
        if info.get("instrumentos_adicionais"):
            est["instrumentos_adicionais"] = list(dict.fromkeys(
                est["instrumentos_adicionais"] + info["instrumentos_adicionais"]))
            _set_campo_estado(est, "integrantes", "CONFIRMADO")
            est.setdefault("perguntas_repetidas", {})["integrantes"] = 0
        # RENATA V2.1 — "não sei" sobre um campo: marca INDEFINIDO_PELO_
        # CLIENTE (não trava) e registra a pendência na ficha.
        for campo in info.get("indefinido") or []:
            # Só marca indefinido quando o campo continua sem valor (se a
            # mensagem trouxe o dado junto, o dado vale).
            if est.get(campo) in (None, [], ""):
                _set_campo_estado(est, campo, "INDEFINIDO_PELO_CLIENTE")
                est.setdefault("perguntas_repetidas", {})[campo] = 0
                # RENATA V2.2.2 — "não sei" também responde à pergunta.
                if est.get("ultima_pergunta") == campo:
                    est["ultima_pergunta"] = None
                if campo == "data":
                    est["data_indefinida"] = True
                rotulo = ROTULOS_CAMPO.get(campo, campo)
                est["pendencias"] = list(dict.fromkeys(
                    (est.get("pendencias") or []) +
                    ["%s indefinido pelo cliente" % rotulo]))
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

        # RENATA V2.1 — confirmação de local (lugares.py): se a Renata
        # sugeriu um local e o cliente respondeu, a resposta decide — 'sim'
        # preenche cidade/bairro/endereço do candidato; 'nao' descarta e a
        # etapa 5 pergunta cidade/bairro; qualquer outra coisa é dado novo
        # (extrair() já rodou) e a confirmação NÃO se repete.
        if est.get("local_candidato") is not None:
            cand = est["local_candidato"]
            est["local_candidato"] = None
            resp = self._interpretar_confirmacao_local(texto)
            if resp == "sim":
                if cand.get("nome"):
                    est["local"] = cand["nome"]
                    _set_campo_estado(est, "local", "CONFIRMADO")
                if cand.get("cidade"):
                    est["cidade"] = cand["cidade"]
                    _set_campo_estado(est, "cidade", "CONFIRMADO")
                    est.setdefault("perguntas_repetidas", {})["cidade_bairro"] = 0
                if cand.get("bairro"):
                    est["bairro"] = cand["bairro"]
                    _set_campo_estado(est, "bairro", "CONFIRMADO")
                    est.setdefault("perguntas_repetidas", {})["cidade_bairro"] = 0
                if cand.get("endereco"):
                    est["endereco"] = cand["endereco"]
                    _set_campo_estado(est, "endereco", "CONFIRMADO")

        # Espelha o evento na oportunidade ativa (memória por evento).
        self._atualizar_oportunidade_ativa(est)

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
                and not est.get("desvio_preco_enviado")):
            desvio, campo_desvio = _msg_desvio_preco(est)
            if desvio is not None:
                est["desvio_preco_enviado"] = True
                if campo_desvio:
                    pr = est.setdefault("perguntas_repetidas", {})
                    pr[campo_desvio] = pr.get(campo_desvio, 0) + 1
                    # RENATA V2.2.2 — o desvio pergunta por um campo: a
                    # resposta do cliente é interpretada nesse contexto.
                    est["ultima_pergunta"] = campo_desvio
                msgs_desvio = []
                etapa_era_1 = est["etapa"] == 1
                if etapa_era_1:
                    est["status"] = "02"
                    msgs_desvio.append(msg_recepcao(
                        est.get("nome"), est.get("perfil_tom"),
                        _saudacao_cliente(texto)))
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
            if not _tem_info_util(info):
                self.salvar()
                msgs_rec = [msg_recepcao(est.get("nome"),
                                         est.get("perfil_tom"),
                                         _saudacao_cliente(texto))]
                if msg_preco_repetido:
                    msgs_rec.append(MSG_CONFIDENCIAL)
                return {"acao": "recepcao", "mensagens": msgs_rec,
                        "estado": est}
            msgs_iniciais = [msg_recepcao(est.get("nome"),
                                          est.get("perfil_tom"),
                                          _saudacao_cliente(texto))]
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
            # RENATA V2.2 — som primeiro (estilo do Adilson): quando a 1ª
            # mensagem já diz o tipo do evento e o som ainda pode ser
            # perguntado, a primeira pergunta é sobre a estrutura de som,
            # antes da data. Só dispara quando a mensagem sinaliza
            # contratação de show (show/contratar/evento/festa/orçamento/
            # apresentação/banda) — um pedido de vídeo de saudação, por
            # exemplo, extrai tipo "aniversário" mas NÃO é show (GAP-12) e
            # não deve receber a pergunta de som. (A pergunta de preço
            # desvia para a data — exemplo do marketing — e já foi tratada
            # acima, antes deste bloco.)
            _sinal_show = any(
                p in _normalizar(texto)
                for p in ("show", "contratar", "evento", "festa", "banda",
                          "orçamento", "orcamento", "apresentação",
                          "apresentacao"))
            if ((info.get("tipo_evento") or est.get("tipo_evento"))
                    and _sinal_show
                    and _campo_pendente(est, "som_no_local")
                    and not est.get("som_perguntado_primeiro")):
                est["som_perguntado_primeiro"] = True
                # RENATA V2.2.2 — a pergunta feita foi sobre o som.
                est["ultima_pergunta"] = "som_no_local"
                if msg_preco_repetido:
                    msgs_iniciais.append(MSG_CONFIDENCIAL)
                msgs_iniciais.append(MSG_SOM)
                est["etapa"] = 3
                est["status"] = "03"
                self.salvar()
                return {"acao": "perguntar_som_primeiro",
                        "mensagens": msgs_iniciais, "estado": est}

        # Avança pelas etapas, pulando as já respondidas (não repetir perguntas).
        msgs = msgs_iniciais
        # RENATA V2.2 — confirmação calorosa de correção do cliente
        # ("Ahh, certo! 100 pessoas então 😊" — exemplo do marketing),
        # antes da próxima pergunta do fluxo.
        if msg_correcao:
            msgs.append(msg_correcao)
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
                if est["data"] is None and not est["data_indefinida"] \
                        and _estado_campo(est, "data") not in (
                            "INDEFINIDO_PELO_CLIENTE", "PENDENTE_HUMANO"):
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
                        resultado = self._consultar(
                            est["data"], horario=est.get("horario"),
                            duracao_horas=_duracao_horas(est.get("duracao")))
                        self._aplicar_resultado_agenda(est, msgs, resultado)
                        est["etapa"] = 5
                else:
                    est["etapa"] = 5
            elif etapa == 5:  # localização: estabelecimento -> cidade/bairro
                # -> endereço completo (opcional). Cidade/bairro ANTES do
                # endereço completo (fluxo 13 passos); o endereço nunca
                # repete a pergunta de local ("Qual o endereço do seu
                # evento?") quando o local já foi informado.
                if not est["local"] and not est["cidade"] \
                        and not est["bairro"] \
                        and _campo_pendente(est, "local"):
                    deve, msg = self._perguntar_campo(
                        est, "local", MSG_LOCAL, MSG_LOCAL_REFORM)
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_local", "mensagens": msgs,
                                "estado": est}
                    # Anti-loop: sem avanço após 2 perguntas — pendência
                    # humana, avança sem perguntar de novo.
                    est["etapa"] = 6
                elif est["local"] and not est["cidade"] \
                        and not est["bairro"] and _falta_localizacao(est):
                    # Local conhecido, cidade/bairro faltando: tenta
                    # confirmar o local sugerido (lugares.py, uma só vez);
                    # sem candidato, pergunta cidade/bairro (NÃO repete
                    # MSG_LOCAL).
                    if not est.get("local_busca_feita"):
                        est["local_busca_feita"] = True
                        cand = self._buscar_local_candidato(est["local"])
                        if cand is not None:
                            msg_conf = self._mensagem_confirmacao_local(cand)
                            if msg_conf:
                                est["local_candidato"] = cand
                                msgs.append(msg_conf)
                                est["status"] = "03"
                                self.salvar()
                                return {"acao": "confirmar_local",
                                        "mensagens": msgs, "estado": est}
                    reform = (
                        "Só pra confirmar, o evento é no %s — em qual "
                        "cidade e bairro fica?" % est["local"])
                    deve, msg = self._perguntar_campo(
                        est, "cidade_bairro", MSG_CIDADE_BAIRRO, reform)
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_cidade_bairro",
                                "mensagens": msgs, "estado": est}
                    est["etapa"] = 6
                # Endereço completo: só depois de cidade E bairro, OPCIONAL e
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
                        est, "duracao", MSG_DURACAO + " " + MSG_DURACAO_OPCOES,
                        MSG_DURACAO_REFORM)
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
                        est, "tipo_evento", MSG_TIPO, MSG_TIPO_REFORM)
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
                        resultado = self._consultar(
                            est["data"], horario=est.get("horario"),
                            duracao_horas=_duracao_horas(est.get("duracao")))
                        self._aplicar_resultado_agenda(est, msgs, resultado)
                    est["agenda_deferida"] = False
                if est["som_no_local"] is None \
                        and _campo_pendente(est, "som_no_local"):
                    deve, msg = self._perguntar_campo(
                        est, "som_no_local", MSG_SOM, MSG_SOM_REFORM)
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_som", "mensagens": msgs,
                                "estado": est}
                if est["som_no_local"] in ("nao", "nao_sabe"):
                    if not est["ambiente"] \
                            and _campo_pendente(est, "ambiente"):
                        deve, msg = self._perguntar_campo(
                            est, "ambiente", MSG_AMBIENTE,
                            MSG_AMBIENTE_REFORM)
                        if deve:
                            msgs.append(msg)
                            est["status"] = "03"
                            self.salvar()
                            return {"acao": "perguntar_ambiente",
                                    "mensagens": msgs, "estado": est}
                    if est["publico"] is None \
                            and _campo_pendente(est, "publico"):
                        deve, msg = self._perguntar_campo(
                            est, "publico", MSG_PUBLICO,
                            MSG_PUBLICO_REFORM)
                        if deve:
                            msgs.append(msg)
                            est["status"] = "03"
                            self.salvar()
                            return {"acao": "perguntar_publico",
                                    "mensagens": msgs, "estado": est}
                avaliacao = avaliar_som(est["tipo_evento"], est["integrantes"],
                                        est["ambiente"], est["publico"],
                                        est["som_no_local"])
                est["avaliacao_som"] = avaliacao
                if avaliacao["mensagem"]:
                    msgs.append(avaliacao["mensagem"])
                    est["som_mensagem_enviada"] = True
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
                if not est["integrantes"] and not est["instrumentos_adicionais"] \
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
                        est, "integrantes", MSG_FORMACAO,
                        MSG_FORMACAO_REFORM)
                    if deve:
                        msgs.append(msg)
                        est["status"] = "03"
                        self.salvar()
                        return {"acao": "perguntar_formacao",
                                "mensagens": msgs, "estado": est}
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
