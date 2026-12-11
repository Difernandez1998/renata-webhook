# ---------------------------------------------------------------------------
# RENATA V2.2.5 — Item 08 (base): tolerância ortográfica.
#
# Utilidades de texto para a Renata entender erros de digitação do cliente
# sem inventar dados — em especial unidades de tempo ("2 goras" = 2 horas).
#
# REGRAS DURAS (decisão do projeto):
# - Só se corrige palavra de unidade de tempo quando ela vem DEPOIS DE UM
#   NÚMERO ("2 goras", "30 minotos") e no contexto adequado (duração ou
#   horário). Palavra solta, sem número, não é corrigida.
# - NUNCA se corrige nome próprio: "Goras Recepções" é um estabelecimento,
#   não "horas". A detecção é automática (palavra capitalizada seguida de
#   termo de estabelecimento) e pode ser forçada com eh_nome_proprio=True.
# - Número FORA DO PADRÃO ("5 goras" — duração de show acima de 4h) NÃO é
#   convertido automaticamente numa opção permitida: o texto fica intacto
#   e a função sinaliza fora_do_padrao=True para o Alex decidir.
# - Só se corrige a distância de 1 edição (Damerau-Levenshtein): "casa"
#   nunca vira "horas".
# ---------------------------------------------------------------------------
import re
import unicodedata

# Duração de show dentro do padrão da Renata (horas). Acima disso, o caso
# vai para o Alex (fora_do_padrao), nunca vira opção permitida sozinho.
DURACAO_HORAS_MAX = 4
DURACAO_MINUTOS_MAX = 180

# Termos que indicam que a palavra capitalizada faz parte do nome de um
# estabelecimento (buffet, salão, sítio...) — e portanto NÃO é unidade
# de tempo com erro de digitação.
_NOMES_ESTABELECIMENTO = {
    "recepcao", "recepcoes", "buffet", "salao", "espaco", "sitio",
    "chacara", "fazenda", "hotel", "resort", "condominio", "clube",
    "casa", "hall", "palco", "arena", "parque", "restaurante", "bar",
    "pub", "pousada", "igreja", "capela", "teatro", "cinema", "museu",
    "escola", "faculdade", "empresa", "escritorio", "loja", "shopping",
    "mercado", "padaria", "farmacia", "hospital", "clinica", "academia",
    "quadra", "campo", "estadio", "ginásio", "ginasio",
}

# Unidades de tempo aceitas: (singular, plural).
_UNIDADES = (("hora", "horas"), ("minuto", "minutos"))


def _sem_acento(texto):
    """Minúsculas, sem acento, para comparação tolerante."""
    texto = unicodedata.normalize("NFD", str(texto))
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return texto.lower()


def damerau_levenshtein(a, b):
    """Distância de Damerau-Levenshtein (implementação própria, sem
    dependências): inserção, remoção, substituição e TRANSPOSIÇÃO de
    dois caracteres adjacentes custam 1 cada. Ex.: "goras"->"horas" = 1
    (substituição g->h); "minutos"->"mintuos" = 1 (transposição u/t)."""
    a = _sem_acento(a)
    b = _sem_acento(b)
    len_a, len_b = len(a), len(b)
    if a == b:
        return 0
    if len_a == 0:
        return len_b
    if len_b == 0:
        return len_a
    # Algoritmo de Damerau-Levenshtein "verdadeiro" (com última linha
    # vista de cada caractere): cobre transposições múltiplas.
    d = [[0] * (len_b + 2) for _ in range(len_a + 2)]
    max_dist = len_a + len_b
    d[0][0] = max_dist
    for i in range(len_a + 1):
        d[i + 1][0] = max_dist
        d[i + 1][1] = i
    for j in range(len_b + 1):
        d[0][j + 1] = max_dist
        d[1][j + 1] = j
    ultimo = {}
    for i in range(1, len_a + 1):
        ultimo_b = 0
        for j in range(1, len_b + 1):
            i1 = ultimo.get(b[j - 1], 0)
            j1 = ultimo_b
            custo = 0 if a[i - 1] == b[j - 1] else 1
            if custo == 0:
                ultimo_b = j
            d[i + 1][j + 1] = min(
                d[i][j] + custo,                    # substituição
                d[i + 1][j] + 1,                    # inserção
                d[i][j + 1] + 1,                    # remoção
                d[i1][j1] + (i - i1 - 1) + 1 + (j - j1 - 1),  # transposição
            )
        ultimo[a[i - 1]] = i
    return d[len_a + 1][len_b + 1]


def parecido(a, b, max_dist=1):
    """True quando `a` e `b` são iguais após normalizar (caixa e acento)
    ou estão a no máximo `max_dist` edições de Damerau-Levenshtein."""
    if _sem_acento(a) == _sem_acento(b):
        return True
    return damerau_levenshtein(a, b) <= max_dist


def _eh_nome_estabelecimento(palavras, indice):
    """True quando palavras[indice] faz parte de um nome de
    estabelecimento: palavra capitalizada seguida de um termo de
    estabelecimento ("Goras Recepções", "Goras Buffet") ou precedida
    de "no/na/em/do/da" + termo de estabelecimento depois."""
    palavra = palavras[indice]
    if not palavra or not palavra[0].isupper():
        return False
    vizinhos = []
    if indice + 1 < len(palavras):
        vizinhos.append(_sem_acento(palavras[indice + 1]))
    if indice + 2 < len(palavras):
        vizinhos.append(_sem_acento(palavras[indice + 2]))
    return any(v in _NOMES_ESTABELECIMENTO for v in vizinhos)


def _unidade_para(palavra):
    """Devolve ("horas"|"minutos", singular?) quando `palavra` está a
    distância <= 1 de uma unidade de tempo; None caso contrário."""
    base = _sem_acento(palavra)
    if len(base) < 4:
        return None
    # Palavra já correta ("horas", "minutos") não é erro: nada a corrigir.
    # O teste é na forma original (com acento): "hóras" NÃO está correta
    # e deve ser corrigida para "horas".
    if palavra.lower() in ("hora", "horas", "minuto", "minutos"):
        return None
    for singular, plural in _UNIDADES:
        for forma in (singular, plural):
            if damerau_levenshtein(base, forma) <= 1:
                return (plural, singular)
    return None


def corrigir_unidade_tempo(texto, contexto="duracao", eh_nome_proprio=False):
    """Corrige erros de digitação em unidades de tempo, SOMENTE no
    contexto adequado.

    texto: mensagem do cliente. contexto: "duracao" (padrão — resposta
    à pergunta de duração do show) ou "horario" (resposta à pergunta
    de horário). eh_nome_proprio: True quando o trecho é nome de
    estabelecimento — nada é corrigido.

    Devolve um dict:
      {"texto": ...,            # texto corrigido (ou o original)
       "corrigido": bool,      # houve alguma correção
       "correcoes": [{"original": "2 goras", "corrigido": "2 horas",
                      "unidade": "horas", "numero": 2}],
       "fora_do_padrao": bool, # número fora do padrão (ex.: 5 horas)
       "motivo": str|None}     # "nome_proprio" | "fora_do_padrao" | None

    Exemplos:
      "2 goras"            -> "2 horas" (corrigido)
      "30 minotos"         -> "30 minutos" (corrigido)
      "Goras Recepções"    -> intacto (nome próprio, detectado)
      "5 goras"            -> intacto + fora_do_padrao=True (p/ o Alex)
      "2 casas"            -> intacto ("casa" está longe de "horas")
    """
    resultado = {"texto": texto, "corrigido": False, "correcoes": [],
                 "fora_do_padrao": False, "motivo": None}
    if not texto or not isinstance(texto, str):
        return resultado
    if eh_nome_proprio:
        resultado["motivo"] = "nome_proprio"
        return resultado
    if contexto not in ("duracao", "horario"):
        contexto = "duracao"

    palavras = texto.split(" ")
    # Índices das palavras que fazem parte de nome de estabelecimento.
    for i, palavra in enumerate(palavras):
        if _eh_nome_estabelecimento(palavras, i):
            resultado["motivo"] = "nome_proprio"
            return resultado

    # Padrão: número + palavra colada a ele ("2 goras", "30 minotos").
    # A correção só acontece quando há número antes da palavra.
    padrao = re.compile(r"(\d+)\s+([A-Za-zÀ-ú]+)")
    correcoes = []
    fora_do_padrao = False

    def _substituir(match):
        nonlocal fora_do_padrao
        numero_txt, palavra = match.group(1), match.group(2)
        numero = int(numero_txt)
        unidade = _unidade_para(palavra)
        if unidade is None:
            return match.group(0)
        plural, singular = unidade
        if plural == "horas":
            limite = 23 if contexto == "horario" else DURACAO_HORAS_MAX
            if numero < 1 or numero > limite:
                fora_do_padrao = True
                return match.group(0)
        else:  # minutos
            if numero < 1 or numero > DURACAO_MINUTOS_MAX:
                fora_do_padrao = True
                return match.group(0)
        forma = singular if numero == 1 else plural
        correcoes.append({"original": match.group(0),
                          "corrigido": "%s %s" % (numero_txt, forma),
                          "unidade": plural, "numero": numero})
        return "%s %s" % (numero_txt, forma)

    novo_texto = padrao.sub(_substituir, texto)
    if fora_do_padrao:
        resultado["fora_do_padrao"] = True
        resultado["motivo"] = "fora_do_padrao"
        # Fora do padrão NÃO é convertido: o texto fica intacto e o
        # caso vai para o Alex — as correções dentro do padrão no
        # mesmo texto também são descartadas, para não misturar.
        resultado["texto"] = texto
        resultado["corrigido"] = False
        resultado["correcoes"] = []
        return resultado
    if correcoes:
        resultado["texto"] = novo_texto
        resultado["corrigido"] = True
        resultado["correcoes"] = correcoes
    return resultado
