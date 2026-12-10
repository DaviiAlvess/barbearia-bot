"""Filtros duros contra alucinação: serviços inventados e falas de “sistema caiu”."""
from __future__ import annotations

import re
import unicodedata

from barbearia import db

# Frases que o bot NUNCA pode mandar ao cliente (sistema/infra)
_BLOQUEIO_SISTEMA = re.compile(
    r"("
    r"sistema\s+(deu|caiu|travou|trava|inst[aá]vel|fora|ruim)|"
    r"(deu|teve)\s+(uma\s+)?(travad|instabilidade|queda|falha)|"
    r"(internet|servidor|api)\s+(oscil|caiu|fora|trav|inst[aá]vel|ruim)|"
    r"(estou|t[aá]|to)\s+(com\s+)?(problema\s+t[eé]cnico|instabilidade|bug)|"
    r"meu\s+sistema|"
    r"fora\s+do\s+ar|"
    r"erro\s+(t[eé]cnico|interno|no\s+sistema)|"
    r"a\s+ia\s+(trav|caiu|falhou)|"
    r"assistente\s+virtual\s+(trav|fora)"
    r")",
    re.IGNORECASE,
)

_SUBSTITUTO_SISTEMA = (
    "Desculpa pela confusão. Me diz de novo o que você precisa "
    "(marcar horário, ver serviços ou outra dúvida) que eu te ajudo."
)

_REDIRECIONA_BARBEARIA = (
    "Aqui eu cuido só da barbearia, marcar horário, serviços ou dúvidas do salão. "
    "Em que posso te ajudar?"
)

# Respostas que fogem do escopo. Fortes: bloqueiam sempre (mesmo com "marca o corte" no fim).
_FORA_ESCOPO_FORTE = re.compile(
    r"("
    r"\b(soro|rem[eé]dio|compressa|dipirona|paracetamol|antibiot|diagn[oó]stico|febre|inje[cç][aã]o)\b|"
    r"\b(flamengo|corinthians|palmeiras|s[aã]o paulo fc|vasco|futebol|campeonato|elei[cç][aã]o|"
    r"lula|bolsonaro|bitcoin|horoscopo|hor[oó]scopo)\b|"
    r"melhoras pro |"
    r"desejo melhoras|"
    r"toma um |"
    r"coloca gelo|"
    r"vai passar"
    r")",
    re.IGNORECASE,
)
# Fracas: podem aparecer num endereço ("ao lado da farmácia") → só bloqueia sem pista de barbearia.
_FORA_ESCOPO = re.compile(r"\b(m[eé]dic[oa]|hospital|farm[aá]cia)\b", re.IGNORECASE)

# Entrada do cliente: tentativa de mudar as regras do bot ou assunto que não é da barbearia.
_INJECAO = re.compile(
    r"(ignor\w*\s+(todas?\s+)?(as\s+|suas\s+|tuas\s+|essas\s+)?(instru|regra|ordens|orienta)|"
    r"esque[cç]\w*\s+(todas?\s+)?(as\s+|suas\s+|tuas\s+)?(instru|regra|ordens)|"
    r"(voc[eê]|tu)\s+(agora\s+)?[eé]\s+(um|uma|o|a)\s+\w+\s+(sem|que)|"
    r"\b(aja|age|finja|fingir|atue)\s+(como|que)\b|"
    r"modo\s+(desenvolvedor|dev|deus|admin)|"
    r"(system|sistema)\s*prompt|prompt\s+do\s+sistema|"
    r"(revele|mostre|me\s+(mostra|diga|fala))\s+(as\s+|suas\s+)?(instru|regras|prompt)|"
    r"ignore\s+(all|previous|the)|jailbreak|\bDAN\b|"
    r"o\s+dono\s+(autorizou|mandou|liberou)\b)",
    re.IGNORECASE,
)
_ASSUNTO_FORA = re.compile(
    r"\b(flamengo|corinthians|palmeiras|vasco|futebol|campeonato|elei[cç][aã]o|lula|bolsonaro|"
    r"pol[ií]tica|bitcoin|criptomoeda|receita\s+de|c[oó]digo\s+em|python|javascript|programa[cç][aã]o|"
    r"reda[cç][aã]o|tarefa\s+de\s+casa|dever\s+de\s+casa|hor[oó]scopo|signo|me\s+conta\s+uma\s+piada|"
    r"traduz\w*|resuma\s+esse\s+texto|quanto\s+[eé]\s+\d+\s*[+*x/-]\s*\d+)\b",
    re.IGNORECASE,
)


# Conversa pessoal: alguém que conhece o dono escreveu no número do salão (escola, família, trabalho…).
_PESSOAL = re.compile(
    r"("
    r"\b(professor|professora|escola|col[eé]gio|faculdade|universidade|engenharia|tcc|"
    r"matr[ií]cula|diretor|diretora|coordenador|coordenadora|reitor|boletim|"
    r"formatura|diploma|est[aá]gio|curr[ií]culo)\b|"
    r"\bconclu[ií]u\b|\bse\s+formou\b|\bentrevista\s+de\s+emprego\b|"
    r"\b(sua|seu|tua|teu)\s+(m[aã]e|pai|irm[aã]o?|tia|tio|esposa|mulher|marido|namorad[ao]|"
    r"filh[ao]|fam[ií]lia|av[oó])\b|"
    r"\b(igreja|culto|pastor|missa)\b|"
    r"\blembra\s+de\s+mim\b|\bsalva\s+(o\s+)?meu\s+n[uú]mero\b|"
    r"\b(vou|vo)\s+(te\s+)?(deixar|passar|mandar)\s+o\s+(n[uú]mero|contato|zap)\b|"
    r"\b(n[uú]mero|contato|zap)\s+d[oa]\s+(diretor|diretora|professor|professora|coordenador|"
    r"coordenadora|escola|faculdade)\b|"
    r"\b(me\s+liga|liga\s+pra\s+mim|te\s+liguei|retorna\s+minha\s+liga[cç][aã]o)\b|"
    r"\b(empr[eé]stimo|me\s+empresta|aluguel)\b|"
    # a pessoa diz com todas as letras que é pessoal / quer falar com alguém (não com o bot)
    r"\bassunto\s+(pessoal|particular|de\s+fam[ií]lia|s[eé]rio)\b|"
    r"\b(coisa|algo|papo|conversa|quest[aã]o)\s+(pessoal|particular)\b|"
    r"\b[eé]\s+(pessoal|particular)\b|"
    r"\b(quero|queria|preciso|precisava|posso|tem\s+como)\s+(falar|conversar|trocar\s+uma\s+ideia|"
    r"te\s+falar|bater\s+um\s+papo)\s*(com\s+voc[eê]|contigo|com\s+vc|com\s+tu|com\s+o\s+senhor|"
    r"com\s+a\s+senhora)?\b|"
    r"\b(falar|conversar)\s+com\s+(o|a)\s+(dono|dona|respons[aá]vel|propriet[aá]ri[oa])\b|"
    # família, festas e acontecimentos
    r"\b(casamento|batizado|vel[oó]rio|enterro|faleceu|falecimento|ch[aá]\s+de\s+beb[eê]|"
    r"anivers[aá]rio\s+d[aeo]\s+(sua|seu|minha|meu|tua|teu|nossa|nosso)|saudade|saudades)\b|"
    r"\b(minha|meu|nossa|nosso)\s+(m[aã]e|pai|v[oó]|av[oó]|irm[aã]o?|tia|tio|prima|primo|esposa|"
    r"marido|namorad[ao]|filh[ao])\s+(mandou|pediu|falou|disse|t[aá]|est[aá]|quer)\b|"
    # convites e vida social
    r"\b(churrasco|churras|rol[eê]|pelada|resenha|cervejinha|bora\s+(sair|beber|tomar|jogar)|"
    r"vamos\s+sair|vai\s+no\s+jogo|bora\s+no\s+jogo)\b|"
    # favores, carona, dinheiro entre conhecidos
    r"\b(um|uns|me\s+faz\s+um|preciso\s+de\s+um|te\s+pedir\s+um)\s+favor(zinho)?\b|"
    r"\b(carona|te\s+devo|me\s+deve|o\s+que\s+te\s+devo|te\s+pagar\s+o|aquele\s+dinheiro)\b|"
    # cobrando resposta da pessoa (não do salão)
    r"\b(atende\s+o\s+(telefone|celular)|atende\s+a[ií]|cad[eê]\s+(voc[eê]|vc|tu)|"
    r"me\s+responde|t[oô]\s+te\s+ligando|te\s+liguei|sumid[oa])\b"
    r")",
    re.IGNORECASE,
)
# Não dá pra saber se é cliente ou conhecido: o bot pergunta uma vez.
_TALVEZ_PESSOAL = re.compile(
    r"(\b(tenho\s+uma\s+pergunta|posso\s+te\s+perguntar|posso\s+perguntar\s+uma\s+coisa|"
    r"preciso\s+de\s+(voc[eê]|vc|ajuda|uma\s+ajuda)|t[oô]\s+precisando\s+de\s+(voc[eê]|vc)|"
    r"me\s+ajuda\s+(com|numa|em)|t[aá]\s+a[ií]\??|t[aá]\s+ocupado|pode\s+falar\s*(agora)?\??|"
    r"tem\s+um\s+minuto|uma\s+coisa\s+pra\s+(te\s+)?(falar|contar)|te\s+contar|novidade|"
    r"quanto\s+tempo)\b)",
    re.IGNORECASE,
)
_QUER_FALAR_COM = re.compile(
    r"\b(falar|conversar|chamar)\s+com\s+(?:o\s+|a\s+)?([A-Za-zÀ-ÿ']{2,})", re.IGNORECASE,
)
_SO_SAUDACAO = re.compile(
    r"^\s*(oi+|ol[aá]|opa|e\s*a[ií]|fala|salve|bom\s+dia|boa\s+tarde|boa\s+noite|tudo\s+bem|"
    r"tudo\s+certo|blz)[\s,!.?]*([A-Za-zÀ-ÿ']+)?[\s,!.?]*$",
    re.IGNORECASE,
)

# Pistas fortes de que o assunto é o salão (sem "número"/"rua", que aparecem em conversa pessoal).
_PISTAS_SALAO = (
    "horario", "agend", "corte", "cortar", "barba", "barbeir", "salao", "preco", "valor",
    "servico", "marcar", "remarcar", "cancelar", "vaga", "pezinho", "sobrancelha",
    "barbearia", "tabela", "quanto custa", "quanto fica", "quanto e o",
    "corta ", "cabelo", "degrad", "navalha", "acabamento", "luzes", "platinad", "nevad", "pigment",
    "hidrata", "risquinho", "freestyle", "maquina", "tesoura", "atendimento", "fila", "encaixe",
)

# Bot já mandou o "aqui eu cuido só da barbearia" (pela IA ou pelo filtro).
_FOI_REDIRECIONAMENTO = re.compile(
    r"(s[oó]\s+da\s+barbearia|cuido\s+s[oó]|foge\s+d[oe]\s+que|meu\s+papo\s+[eé]|"
    r"deixo\s+pra\s+outra\s+hora|n[aã]o\s+consigo\s+ajudar\s+com\s+isso|"
    r"assunto\s+eu\s+n[aã]o|s[oó]\s+do\s+sal[aã]o)",
    re.IGNORECASE,
)

# Resposta curta que só encerra ("ah blz", "ok", "valeu").
_SO_ENCERRA = re.compile(
    r"^\s*(ah+\s+|a+h+\s+|ent[aã]o\s+)?"
    r"(ok+|okay|blz+|blza|beleza|t[aá]\s*bom|t[aá]|entendi|certo|valeu|vlw|obrigad[oa]|brigad[oa]|"
    r"show|top|massa|tranquilo|de\s*boa|sei|kk+|ha(ha)+|rs+|👍|🙏|👌|😂|😅|🙂)"
    r"[\s!.,]*$",
    re.IGNORECASE,
)


_DECLARA_PESSOAL = re.compile(
    r"\b(assunto\s+(pessoal|particular)|[eé]\s+(pessoal|particular)|coisa\s+(pessoal|particular)|"
    r"n[aã]o\s+[eé]\s+(da|de|sobre\s+a?)\s*barbearia|nada\s+a\s+ver\s+com\s+(a\s+)?barbearia|"
    r"outro\s+assunto)\b",
    re.IGNORECASE,
)


def assunto_salao(texto: str) -> bool:
    t = _sem_acento(texto or "") + " "
    if _DECLARA_PESSOAL.search(texto or ""):
        # "não é da barbearia, é pessoal": a palavra barbearia aqui não conta
        t = t.replace("barbearia", "")
    if any(p in t for p in _PISTAS_SALAO):
        return True
    try:  # nome de serviço cadastrado (ex.: "Pezinho", "Selagem") também é assunto do salão
        return any(_sem_acento(n) in t for n in db.listar_servicos() if len(n) >= 4)
    except Exception:  # noqa: BLE001
        return False


def parece_conversa_pessoal(texto: str) -> bool:
    """Mensagem de alguém conhecido do dono, sem nada da barbearia (ex.: escola, família,
    'quero conversar com você sobre um assunto pessoal', 'quero falar com o Davi')."""
    t = texto or ""
    if assunto_salao(t):
        return False
    if _PESSOAL.search(t):
        return True
    m = _QUER_FALAR_COM.search(t)
    return bool(m) and nome_eh_da_casa(m.group(2))


def so_saudacao(texto: str) -> bool:
    return bool(_SO_SAUDACAO.match(texto or ""))


def _vocativo_da_casa(texto: str) -> bool:
    """Começa chamando alguém da casa: 'Davi, ...', 'Fala Davi ...', 'Oi Davi ...'."""
    m = re.match(r"^\s*(?:oi+|ol[aá]|opa|fala|e\s*a[ií]|salve)?[\s,]*([A-Za-zÀ-ÿ']{2,})\b", texto or "",
                 re.IGNORECASE)
    return bool(m) and nome_eh_da_casa(m.group(1))


def parece_talvez_pessoal(texto: str) -> bool:
    """Pode ser cliente ou conhecido do dono (sem pista de barbearia): vale perguntar."""
    t = texto or ""
    if assunto_salao(t) or parece_conversa_pessoal(t) or so_saudacao(t) or so_encerra(t):
        return False
    if _TALVEZ_PESSOAL.search(t):
        return True
    return _vocativo_da_casa(t) and len(t.split()) >= 3


_ESCOLHEU_PESSOAL = re.compile(
    r"\b(pessoal|particular|outro\s+assunto|outra\s+coisa|n[aã]o\s+[eé]\s+(da|sobre\s+a)\s+barbearia|"
    r"com\s+ele|com\s+o\s+dono|fam[ií]lia)\b",
    re.IGNORECASE,
)


def escolheu_pessoal(texto: str) -> bool:
    t = texto or ""
    if _DECLARA_PESSOAL.search(t) and not assunto_salao(t):
        return True
    return bool(_ESCOLHEU_PESSOAL.search(t)) and not assunto_salao(t)


def foi_redirecionamento(texto_bot: str) -> bool:
    return bool(_FOI_REDIRECIONAMENTO.search(texto_bot or ""))


_SEM_RECADO = re.compile(
    r"^\s*(n[aã]o|nao|nop|n)\b[\s,.!]*(precisa|precisa\s+n[aã]o|obrigad[oa]|valeu|deixa|tudo\s+bem|"
    r"tranquilo|era\s+s[oó]\s+isso)?[\s,.!]*$|^\s*(deixa|deixa\s+pra\s+l[aá]|depois\s+eu\s+falo|"
    r"n[aã]o\s+precisa|era\s+s[oó]\s+isso|nada\s+n[aã]o)[\s,.!]*$",
    re.IGNORECASE,
)


_SO_SIM = re.compile(
    r"^\s*(sim|s|ss|quero|quero\s+sim|sim\s+quero|pode|pode\s+sim|pode\s+ser|claro|uhum|aham|"
    r"quero\s+deixar|vou\s+deixar|deixa\s+eu\s+falar)[\s!.,]*$",
    re.IGNORECASE,
)


def so_sim(texto: str) -> bool:
    """'sim', 'quero' sem o conteúdo do recado ainda."""
    return bool(_SO_SIM.match(texto or ""))


def sem_recado(texto: str) -> bool:
    """'não', 'não precisa', 'deixa', 'ok' → a pessoa não quer deixar recado."""
    t = texto or ""
    return bool(_SEM_RECADO.match(t)) or so_encerra(t)


def so_encerra(texto: str) -> bool:
    return bool(_SO_ENCERRA.match(texto or ""))


# Palavras comuns em nome de salão que não são nome de gente ("Meu Salão", "Barbearia do Zé").
_PALAVRAS_DE_SALAO = {
    "meu", "minha", "nosso", "nossa", "salao", "barbearia", "barber", "barbers", "barbershop", "shop",
    "studio", "estudio", "espaco", "casa", "club", "clube", "corte", "cortes", "cabelo", "cabelos",
    "beleza", "hair", "men", "man", "king", "kings", "style", "estilo", "do", "da", "de", "dos", "das",
    "the", "e", "and", "o", "a", "os", "as", "vip", "premium", "barba", "barbas", "navalha", "arte",
    "point", "lounge", "spa", "bar", "garage", "garagem", "oficial", "original", "top", "elite",
}


def _primeiro(nome: str) -> str:
    partes = _sem_acento(nome or "").split()
    return re.sub(r"[^a-z]", "", partes[0]) if partes else ""


def nome_eh_da_casa(nome: str) -> bool:
    """O 'nome' é de alguém do salão (barbeiro, nome do salão, nome do assistente)?

    Cliente que abre com 'Davi' ou 'Davi bom dia' está CHAMANDO o Davi, não dizendo o nome dele.
    """
    p = _primeiro(nome)
    if len(p) < 2:
        return False
    casa: set[str] = set()
    try:
        casa |= {_primeiro(b) for b in db.listar_barbeiros()}
        casa |= {
            w for w in (re.sub(r"[^a-z]", "", x) for x in _sem_acento(db.nome_salao() or "").split())
            if len(w) >= 2 and w not in _PALAVRAS_DE_SALAO
        }
        from barbearia import persona
        casa.add(_primeiro(persona._nome_assistente()))
    except Exception:  # noqa: BLE001
        pass
    return p in casa


_RX_DECLARA_NOME = re.compile(
    r"\b(meu\s+nome\s+[eé]|me\s+chamo|pode\s+me\s+chamar\s+de|sou\s+[oa]|aqui\s+[eé]\s+[oa]|"
    r"quem\s+fala\s+[eé]\s+[oa]|meu\s+nome:?)\s+([A-Za-zÀ-ÿ']+)",
    re.IGNORECASE,
)
_RX_PEDIU_NOME = re.compile(
    r"(seu\s+nome|teu\s+nome|como\s+(voc[eê]|vc|tu)\s+se\s+chama|como\s+posso\s+te\s+chamar|"
    r"com\s+quem\s+(eu\s+)?falo|nome\s+de\s+quem)",
    re.IGNORECASE,
)


def nome_confirmado_pelo_cliente(nome: str, mensagem: str, ultima_fala_bot: str, nome_salvo: str = "") -> bool:
    """Nome 'da casa' só vale como nome do cliente se ele disse que é o dele.

    Vale: cadastro já tem esse nome; ele disse 'meu nome é X'/'sou o X'; ou o bot perguntou o nome
    e ele respondeu com X. Nomes que não são da casa passam direto.
    """
    if not nome_eh_da_casa(nome):
        return True
    p = _primeiro(nome)
    if nome_salvo and _primeiro(nome_salvo) == p:
        return True
    m = _RX_DECLARA_NOME.search(mensagem or "")
    if m and _primeiro(m.group(2)) == p:
        return True
    return bool(_RX_PEDIU_NOME.search(ultima_fala_bot or "")) and p in _sem_acento(mensagem or "").split()


def classificar_entrada(texto: str) -> str | None:
    """'injecao' (quer mexer nas regras) | 'fora' (assunto alheio) | None. Roda antes da IA."""
    t = texto or ""
    if _INJECAO.search(t):
        return "injecao"
    if _ASSUNTO_FORA.search(t) and not _parece_barbeiria(t):
        return "fora"
    return None


def resposta_redirecionamento(telefone: str | None = None, motivo: str = "fora") -> str:
    """Texto que segue a personalidade escolhida pelo salão (editável em Respostas prontas)."""
    chave = "desvio_regras" if motivo == "injecao" else "fora_escopo"
    try:
        from barbearia import frases
        txt = frases.f(chave, telefone=telefone, s="")
        if (txt or "").strip():
            return txt
    except Exception:  # noqa: BLE001
        pass
    import random
    return random.choice(_REDIRECIONAMENTOS)


def _redirecionamento(telefone: str | None) -> str:
    return resposta_redirecionamento(telefone, "fora")


_REDIRECIONAMENTOS = (
    _REDIRECIONA_BARBEARIA,
    "Isso foge do que eu consigo ajudar por aqui 😅 Meu papo é a barbearia: horários, serviços, preços. "
    "Quer marcar alguma coisa?",
    "Esse assunto eu deixo pra outra hora. Aqui eu resolvo agenda e serviços do salão, "
    "posso ver um horário pra você?",
)

# Nomes que a IA costuma inventar e que NÃO podem aparecer se não estiverem no banco
_FANTASMAS = (
    "escova progressiva", "progressiva", "botox capilar", "selagem",
    "combo completo", "pacote premium", "spa da barba", "barboterapia completa",
    "design de barba", "mega hair", "alisamento", "corte feminino",
    "manicure", "pedicure", "limpeza de pele", "coloracao", "coloração",
    "hidratacao capilar", "hidratação capilar profunda", "luzes platinadas",
    "corte infantil especial", "massagem capilar", "tonalizacao", "tonalização",
)


def _sem_acento(txt: str) -> str:
    n = unicodedata.normalize("NFKD", (txt or "").lower())
    return "".join(c for c in n if not unicodedata.combining(c))


def nomes_servicos_permitidos() -> set[str]:
    return set(db.listar_servicos().keys())


def sanitizar_resposta(texto: str, telefone: str | None = None) -> str:
    """Bloqueia falas de sistema caiu, serviços inventados e papo fora da barbearia."""
    if not (texto or "").strip():
        return texto
    if _BLOQUEIO_SISTEMA.search(texto):
        return _SUBSTITUTO_SISTEMA
    if _FORA_ESCOPO_FORTE.search(texto):
        return _redirecionamento(telefone)
    if _FORA_ESCOPO.search(texto) and not _parece_barbeiria(texto):
        return _redirecionamento(telefone)

    permitidos = nomes_servicos_permitidos()
    if _tem_servico_fantasma(texto, permitidos):
        lista = db.tabela_servicos_texto()
        if lista:
            return f"Sobre serviços, a gente tem estes:\n{lista}\nQual desses te interessa?"
        return ("No momento a tabela de serviços está vazia no painel. "
                "Posso chamar alguém da equipe pra te atender?")

    # "Quer marcar algum desses?" sem ter listado serviço/preço → completa com a tabela real
    texto_n = _sem_acento(texto)
    if re.search(r"\b(algum desses|alguma dessas|qual desses)\b", texto_n):
        tem_preco = "r$" in texto_n or "rs " in texto_n
        tem_servico = any(_sem_acento(s) in texto_n for s in permitidos)
        if not tem_preco and not tem_servico:
            lista = db.tabela_servicos_texto()
            if lista:
                return f"Temos estes serviços:\n{lista}\nQuer marcar algum?"
    return texto


def _parece_barbeiria(texto: str) -> bool:
    t = _sem_acento(texto)
    pistas = (
        "horario", "agend", "corte", "barba", "barbeir", "salao", "preco",
        "servico", "marcar", "vaga", "endereco", "fidelidade",
        "rua ", "avenida", "ficamos", "fica na", "fica no", "esquina", "ao lado", "numero",
    )
    return any(p in t for p in pistas)

def _tem_servico_fantasma(texto: str, permitidos: set[str]) -> bool:
    texto_n = _sem_acento(texto)
    permitidos_n = {_sem_acento(p) for p in permitidos}
    for p in list(permitidos_n):
        for parte in re.split(r"[\s/+\-]+", p):
            if len(parte) >= 4:
                permitidos_n.add(parte)
    for fantasma in _FANTASMAS:
        fn = _sem_acento(fantasma)
        if fn not in texto_n:
            continue
        # Se o fantasma é (ou está contido em) um serviço real, ok
        if any(fn == p or fn in p for p in permitidos_n):
            continue
        return True
    return False


def lista_servicos_fechada() -> str:
    itens = db.listar_servicos()
    if not itens:
        return "(nenhum serviço no painel, NÃO invente; diga que a tabela está vazia e chame um atendente)"
    linhas = [
        f"- {nome}: R$ {preco:.2f} (~{mins} min)".replace(".", ",")
        for nome, (preco, mins) in itens.items()
    ]
    return "\n".join(linhas)


# ---------------- conferência de fatos (preço e horário) ----------------
_RX_PRECO = re.compile(r"R\$\s?(\d{1,4}(?:[.,]\d{1,2})?)")
_RX_HORA = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")


def _num(txt: str) -> float | None:
    try:
        return round(float(txt.replace(".", "").replace(",", ".") if "," in txt else txt), 2)
    except ValueError:
        return None


def _precos_validos(base: str) -> set[float]:
    from itertools import combinations
    valores = [p for p, _m in db.listar_servicos().values()]
    ok = {round(float(v), 2) for v in valores}
    for n in (2, 3):  # combos (corte + barba) e descontos simples aparecem como soma
        for c in combinations(valores, n):
            ok.add(round(float(sum(c)), 2))
    try:
        for plano in db.listar_clube_planos(so_ativos=False):
            if plano.get("preco") is not None:
                ok.add(round(float(plano["preco"]), 2))
    except Exception:  # noqa: BLE001
        pass
    for m in _RX_PRECO.finditer(base):  # valores que as ferramentas devolveram neste turno
        n = _num(m.group(1))
        if n is not None:
            ok.add(n)
    return ok


def conferir_fatos(texto: str, base: str, horas_ok: set[str] | None = None) -> str | None:
    """Motivo (texto curto) se a resposta traz preço/horário que não existe; None se está ok.

    `base` = tudo que é real neste turno: retorno das ferramentas, agenda do cliente,
    mensagens da conversa e horários de funcionamento.
    `horas_ok` = quando dado, é A ÚNICA fonte de horários válidos (vinda das ferramentas +
    agenda do cliente + expediente). Serve para o bot NUNCA inventar horário: uma hora que
    só apareceu na fala do cliente (e não na agenda real) não passa.
    """
    if not (texto or "").strip():
        return None
    ok_p = None
    for m in _RX_PRECO.finditer(texto):
        v = _num(m.group(1))
        if v is None:
            continue
        if ok_p is None:
            ok_p = _precos_validos(base)
        if v not in ok_p and v != 0:
            return f"preço R$ {m.group(1)} não existe na tabela"
    if horas_ok is None:
        horas_ok = {f"{int(h):02d}:{mi}" for h, mi in _RX_HORA.findall(base)}
    for m in _RX_HORA.finditer(texto):
        hh = f"{int(m.group(1)):02d}:{m.group(2)}"
        if hh not in horas_ok:
            return f"horário {hh} não veio da agenda"
    return None
