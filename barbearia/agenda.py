"""Regras da agenda: dias abertos, horários livres por barbeiro, agendar e cancelar."""
import contextlib
import logging
import unicodedata
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import config
from barbearia import db, tenancy

TZ = ZoneInfo(config.FUSO_HORARIO)
FMT = "%Y-%m-%d %H:%M"
DIAS_SEMANA = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


class ErroAgenda(Exception):
    """Erro com mensagem amigável para a IA repassar ao cliente."""


def agora():
    return datetime.now(TZ).replace(tzinfo=None)


def _sid() -> int:
    return int(tenancy.salao_id())


def _normalizar(txt):
    txt = unicodedata.normalize("NFKD", txt.lower().strip())
    return "".join(c for c in txt if not unicodedata.combining(c))


def servicos():
    """Tabela atual (painel ou config.py): {nome: (preco, minutos)}."""
    return db.listar_servicos()


# Jeito que o cliente fala → palavra do serviço na tabela
_SINONIMOS_SERVICO = {
    "cabelo": "corte", "cortar": "corte", "cortes": "corte", "degrade": "corte",
    "degradee": "corte", "disfarcado": "corte", "navalhado": "corte", "social": "corte",
    "maquina": "corte", "maquininha": "corte", "tesoura": "corte", "americano": "corte",
    "barbas": "barba", "bigode": "barba", "cavanhaque": "barba", "barbear": "barba",
    "sobrancelhas": "sobrancelha", "sombrancelha": "sobrancelha", "pe": "pezinho",
    "acabamento": "pezinho", "luzes": "luzes", "luz": "luzes", "nevou": "platinado",
    "nevado": "platinado", "descolorir": "platinado", "descoloracao": "platinado",
    "hidratar": "hidratacao", "pigmentar": "pigmentacao",
}
_PALAVRAS_VAZIAS = {"e", "com", "de", "do", "da", "um", "uma", "o", "a", "quero", "fazer",
                    "so", "mais", "pra", "para", "no", "na", "meu", "minha", "tambem"}


def _tokens_servico(txt: str) -> list[str]:
    import re
    base = _normalizar(txt).replace("+", " e ").replace("/", " / ")
    out = []
    for t in re.findall(r"[a-z0-9/]+", base):
        if t in _PALAVRAS_VAZIAS:
            continue
        out.append(_SINONIMOS_SERVICO.get(t, t))
    return out


def _servico_por_palavras(nome: str, tabela, *, fuzzy: bool = True) -> str | None:
    """'barba e cabelo' → Corte + Barba; 'corte+barba' → Corte + Barba; 'cort' → Corte."""
    import difflib
    pedidos = set(_tokens_servico(nome)) - {"/"}
    if not pedidos:
        return None
    # cada serviço vira alternativas de conjuntos de palavras ("Luzes / Platinado" = 2 jeitos)
    alternativas: list[tuple[str, set[str]]] = []
    vocab: set[str] = set()
    for s in tabela:
        principal, _, extra = s.partition("(")
        for alt in principal.split("/"):
            toks = {t for t in _tokens_servico(alt) if t != "/"}
            if toks:
                alternativas.append((s, toks))
                vocab |= toks
        for alt in extra.rstrip(")").split("/"):
            toks = {t for t in _tokens_servico(alt) if t != "/"}
            if toks:
                alternativas.append((s, toks))
                vocab |= toks
    # erro de digitação / prefixo: "cort" → corte, "brba" → barba
    corrigidos = set()
    for t in pedidos:
        if t in vocab:
            corrigidos.add(t)
            continue
        if not fuzzy:
            continue
        pref = [v for v in vocab if len(t) >= 4 and (v.startswith(t) or t.startswith(v))]
        if pref:
            corrigidos.add(sorted(pref, key=len)[0])
            continue
        perto = difflib.get_close_matches(t, sorted(vocab), n=1, cutoff=0.8)
        if perto:
            corrigidos.add(perto[0])
    melhores = [(s, toks) for s, toks in alternativas if toks <= corrigidos]
    if not melhores:
        return None
    melhores.sort(key=lambda x: -len(x[1]))
    return melhores[0][0]


def achar_servico(nome):
    tabela = servicos()
    alvo = _normalizar(nome or "")
    for s in tabela:
        if _normalizar(s) == alvo:
            return s
    por_palavra = _servico_por_palavras(nome or "", tabela)
    if por_palavra:
        return por_palavra
    alvo = alvo.replace("+", "e")
    nomes = {s: _normalizar(s).replace("+", "e").split(" (")[0] for s in tabela}
    for s, ns in nomes.items():  # "platinado" -> "Luzes / Platinado"
        if alvo in ns:
            return s
    # "quero corte e barba" -> pega o nome mais longo contido no texto
    for s, ns in sorted(nomes.items(), key=lambda x: -len(x[1])):
        if ns in alvo:
            return s
    raise ErroAgenda(f"Serviço '{nome}' não existe. Serviços: {', '.join(tabela)}")


def barbeiros():
    """Equipe atual (painel ou config.py)."""
    return db.listar_barbeiros()


def achar_barbeiro(nome):
    if not nome:
        return None
    equipe = barbeiros()
    alvo = _normalizar(nome)
    for pref in ("com o ", "com a ", "o ", "a ", "seu ", "barbeiro "):
        if alvo.startswith(pref):
            alvo = alvo[len(pref):].strip()
    if alvo in ("", "qualquer", "qualquer um", "tanto faz", "quem tiver", "quem estiver livre",
                "nenhum", "sem preferencia", "qualquer barbeiro"):
        return None
    for b in equipe:
        if _normalizar(b) == alvo:
            return b
    # "Rafa" → Rafael, "Rafael Souza" → Rafael
    parecidos = [
        b for b in equipe
        if _normalizar(b).split()[0].startswith(alvo[:4]) and len(alvo) >= 3
        or alvo.split()[0] == _normalizar(b).split()[0]
    ]
    if len(parecidos) == 1:
        return parecidos[0]
    raise ErroAgenda(f"Não temos barbeiro chamado '{nome}'. Equipe: {', '.join(equipe)}")


def ler_data(txt):
    try:
        return datetime.strptime(txt, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        raise ErroAgenda("Data inválida, use o formato AAAA-MM-DD.") from None


def _proximo_dia_semana(alvo: int, a_partir: date | None = None) -> date:
    """Próxima ocorrência do weekday (0=segunda … 6=domingo), incluindo hoje."""
    base = a_partir or agora().date()
    delta = (alvo - base.weekday()) % 7
    return base + timedelta(days=delta)


def interpretar_data(txt: str) -> dict:
    """Converte 'hoje', 'amanhã', 'sábado', '21/11', '2026-11-21' em data + dia_semana corretos.

    Use SEMPRE antes de falar o dia da semana para o cliente — não invente.
    """
    if not txt or not str(txt).strip():
        raise ErroAgenda("Informe a data (ex.: sábado, amanhã, 21/11 ou 2026-11-21).")
    import re
    bruto = str(txt).strip()
    n = _normalizar(bruto)
    n = re.sub(r"[!?.,]+$", "", n).strip()
    hoje = agora().date()
    # "pra amanhã", "no sábado", "dia 25", "essa sexta"
    n = re.sub(r"^(?:(?:pra|para|no|na|nesse|nessa|neste|nesta|esse|essa|este|esta|o|a|"
               r"dia|de|em|ate|proximo|proxima)\s+)+", "", n).strip()
    que_vem = bool(re.search(r"\b(que vem|proxim[oa])\b", _normalizar(bruto)))
    n = re.sub(r"\s*(que vem|-?feira)\b", "", n).strip()
    d = None

    if n in ("hoje", "hj", "agora", "hoje mesmo"):
        d = hoje
    elif n in ("depois de amanha", "dps de amanha", "depois d amanha"):
        d = hoje + timedelta(days=2)
    elif n.startswith("amanh") or n in ("amnh", "amn", "amanah", "amanha cedo", "manha cedo"):
        d = hoje + timedelta(days=1)
    elif n in ("ontem", "anteontem") or n.startswith("semana passada"):
        raise ErroAgenda("Essa data já passou. Pergunte para qual dia a partir de hoje.")
    elif n in ("fim de semana", "final de semana", "fds"):
        d = _proximo_dia_semana(5, hoje)
    elif n in ("semana", "semana que vem", "proxima semana") or n.startswith("semana"):
        raise ErroAgenda(
            "Semana que vem é vago: pergunte qual dia da semana o cliente prefere."
        )
    if d is None and (m := re.fullmatch(r"(?:daqui|em|dentro de)\s*(?:a\s*)?(\d{1,2})\s*dias?", n)):
        d = hoje + timedelta(days=int(m.group(1)))
    if d is None and (m := re.fullmatch(r"(\d{1,2})", n)):
        # "dia 25": este mês; se já passou, o próximo
        dia = int(m.group(1))
        ano, mes = hoje.year, hoje.month
        for _ in range(3):
            try:
                cand = date(ano, mes, dia)
                if cand >= hoje:
                    d = cand
                    break
            except ValueError:
                pass
            mes += 1
            if mes > 12:
                mes, ano = 1, ano + 1
        if d is None:
            raise ErroAgenda(f"Dia {dia} não existe nos próximos meses.")
    if d is None:
        # AAAA-MM-DD
        try:
            d = ler_data(bruto[:10] if len(bruto) >= 10 and bruto[4] == "-" else bruto)
        except ErroAgenda:
            d = None
        # DD/MM ou DD/MM/AAAA
        m_dm = re.search(r"\b(\d{1,2})\s*[/.-]\s*(\d{1,2})(?:\s*[/.-]\s*(\d{2,4}))?\b", bruto)
        if d is None and m_dm:
            partes = [g for g in m_dm.groups() if g]
            try:
                dia, mes = int(partes[0]), int(partes[1])
                ano = int(partes[2]) if len(partes) >= 3 else hoje.year
                if ano < 100:
                    ano += 2000
                d = date(ano, mes, dia)
                if d < hoje and len(partes) < 3:
                    d = date(ano + 1, mes, dia)
            except (ValueError, IndexError):
                d = None
        # nome do dia da semana → próxima ocorrência
        if d is None:
            primeira = n.split()[0] if n.split() else ""
            for i, nome in enumerate(DIAS_SEMANA):
                nn = _normalizar(nome)
                if primeira == nn or primeira == nn[:3] or (
                    len(primeira) >= 4 and nn.startswith(primeira)
                ):
                    d = _proximo_dia_semana(i, hoje)
                    if que_vem and d == hoje:
                        d = hoje + timedelta(days=7)
                    break
        if d is None:
            raise ErroAgenda(
                f"Não entendi a data '{txt}'. Use hoje, amanhã, um dia da semana "
                f"(sábado…), DD/MM ou AAAA-MM-DD."
            )

    aberto = expediente(d) is not None
    return {
        "ok": True,
        "pedido": bruto,
        "data": d.isoformat(),
        "dia_semana": DIAS_SEMANA[d.weekday()],
        "dd_mm": d.strftime("%d/%m"),
        "rotulo": (
            "hoje" if d == hoje else
            "amanhã" if d == hoje + timedelta(days=1) else
            DIAS_SEMANA[d.weekday()]
        ),
        "aberto": aberto,
        "texto": (
            f"{DIAS_SEMANA[d.weekday()]} {d.strftime('%d/%m/%Y')} ({d.isoformat()})"
            + (" — aberto" if aberto else " — FECHADO")
        ),
    }


def interpretar_hora(txt: str) -> dict:
    """Converte fala solta do cliente em HH:MM 24h (padrão da casa).

    Entende "1h", "1 da tarde", "às 2", "15h", "3:30". Ao falar com o cliente
    use sempre `hora` (13:00, 14:00) — nunca "1h" nem "das 1 às 2".
    """
    import re

    bruto = (txt or "").strip()
    if not bruto:
        raise ErroAgenda("Informe a hora (ex.: 13:00, 15h, 1 da tarde).")
    n = _normalizar(bruto).replace("-", " ")
    _palavras_num = {
        "uma": 1, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7,
        "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13,
        "catorze": 14, "quatorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17,
        "dezoito": 18, "dezenove": 19, "vinte": 20, "trinta": 30, "quarenta": 40,
    }
    n = re.sub(r"\bvinte e (uma|duas|tres)\b",
               lambda m: str(20 + _palavras_num[m.group(1)]), n)
    n = re.sub(r"\bquarenta e cinco\b", "45", n)
    n = re.sub(r"\b(" + "|".join(_palavras_num) + r")\b",
               lambda m: str(_palavras_num[m.group(1)]), n)
    if "meio dia e meia" in n or "meio dia e media" in n:
        return {"hora": "12:30", "bruto": bruto, "como_falar": "Fale 12:30."}
    if "meio dia" in n:
        return {"hora": "12:00", "bruto": bruto, "como_falar": "Fale 12:00."}

    manha = bool(re.search(r"\b(manha|da manha|madrugada)\b", n))
    tarde = bool(re.search(r"\b(tarde|da tarde)\b", n))
    noite = bool(re.search(r"\b(noite|da noite)\b", n))

    hh = mm = None
    # 13:00 / 13h30 / 15h
    m = re.search(r"\b([01]?\d|2[0-3])\s*[h:]\s*([0-5]\d)?\b", n)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2) or 0)
    else:
        # "1 da tarde", "às 2", "2", "as 14"
        m = re.search(
            r"\b(?:as|a)?\s*([01]?\d|2[0-3])\s*"
            r"(?:hrs?|horas?)?\b",
            n,
        )
        if m:
            hh, mm = int(m.group(1)), 0
            # "10 e meia", "2 e 15", "9 e 45"
            resto = n[m.end():]
            m2 = re.match(r"\s*(?:h|hs|hrs?|horas?)?\s*e\s*(meia|[0-5]?\d)\b", resto)
            if m2:
                mm = 30 if m2.group(1) == "meia" else int(m2.group(1))
                if mm > 59:
                    mm = 0

    if hh is None:
        raise ErroAgenda(
            f"Não entendi a hora '{bruto}'. Use 13:00, 15h, 1 da tarde, etc."
        )

    if hh >= 13 or manha:
        pass
    elif (tarde and 1 <= hh <= 6) or (noite and 1 <= hh <= 11) or (1 <= hh <= 7):
        # "1h"/"às 2" / "1 da tarde" → 13:00/14:00 (24h)
        hh += 12

    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ErroAgenda(f"Hora inválida '{bruto}'.")
    hora = f"{hh:02d}:{mm:02d}"
    return {
        "hora": hora,
        "bruto": bruto,
        "como_falar": (
            f"Cliente disse '{bruto}' → {hora} (24h). "
            f"Confirme como {hora}, nunca '1h' ou faixa 'das 1 às 2'."
        ),
    }


def _hm(d: date, hhmm: str):
    """Aceita HH:MM ou fala solta ('1h', '15h') — grava sempre 24h."""
    s = str(hhmm or "").strip()
    if ":" in s:
        try:
            h, m = map(int, s.split(":")[:2])
            if 0 <= h <= 23 and 0 <= m <= 59:
                return datetime(d.year, d.month, d.day, h, m)
        except ValueError:
            pass
    hora = interpretar_hora(s)["hora"]
    h, m = map(int, hora.split(":"))
    return datetime(d.year, d.month, d.day, h, m)


def _bloqueios(d: date) -> list[dict]:
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, barbeiro, motivo, hora_inicio, hora_fim
               FROM bloqueios WHERE salao_id = ? AND data = ?""",
            (_sid(), d.isoformat()),
        ).fetchall()
    return [dict(r) for r in rows]


def _eh_dia_inteiro(b: dict) -> bool:
    return not (b.get("hora_inicio") or "").strip()


def motivo_fechado(d: date):
    """Se a barbearia inteira estiver bloqueada nesse dia (feriado etc.), devolve o motivo."""
    for b in _bloqueios(d):
        if b["barbeiro"] is None and _eh_dia_inteiro(b):
            return b["motivo"] or "fechado"
    return None


def expediente(d: date):
    """Retorna (abre, fecha) do dia ou None se fechado."""
    try:
        from barbearia import autonomia
        faixa = autonomia.horarios_funcionamento().get(d.weekday())
    except Exception:  # noqa: BLE001
        faixa = config.HORARIO_FUNCIONAMENTO.get(d.weekday())
    if not faixa or motivo_fechado(d):
        return None
    return _hm(d, faixa[0]), _hm(d, faixa[1])


def barbeiros_para_campanha(d: date) -> list[str]:
    """Barbeiros que podem atender num dia especial de campanha: ignora o 'fechado' do dia e a
    folga de fim de semana, mas respeita folga/bloqueio de DIA INTEIRO marcado nessa data exata."""
    de_folga = {
        b["barbeiro"] for b in _bloqueios(d)
        if b["barbeiro"] and _eh_dia_inteiro(b)
    }
    return [b for b in barbeiros() if b not in de_folga]


def barbeiros_do_dia(d: date):
    if not expediente(d):
        return []
    # só folga de DIA INTEIRO tira o barbeiro; faixa (almoço/ausência) só bloqueia o horário
    de_folga = {
        b["barbeiro"] for b in _bloqueios(d)
        if b["barbeiro"] and _eh_dia_inteiro(b)
    }
    return [b for b, info in barbeiros().items()
            if d.weekday() not in info.get("folgas", []) and b not in de_folga]


def _intervalo_almoco(d: date, barbeiro: str | None) -> tuple[datetime, datetime] | None:
    """Almoço efetivo do dia: personalizado do barbeiro → salão → config.py."""
    wd = str(d.weekday())
    if barbeiro:
        info = barbeiros().get(barbeiro) or {}
        por = info.get("almoco_por_dia") or {}
        if wd in por:
            bloco = por[wd]
            if not bloco:
                return None  # explicitamente sem almoço nesse dia
            return _hm(d, bloco["inicio"]), _hm(d, bloco["fim"])
        if info.get("almoco"):
            a = info["almoco"]
            return _hm(d, a["inicio"]), _hm(d, a["fim"])

    salao = db.almoco_salao()
    if salao.get("modo") == "por_dia":
        por = salao.get("por_dia") or {}
        if wd in por:
            bloco = por[wd]
            if not bloco:
                return None  # sem almoço nesse dia → contínuo
            return _hm(d, bloco["inicio"]), _hm(d, bloco["fim"])
        # dia sem entrada em por_dia → cai no fixo do salão
    fixo = salao.get("fixo")
    if fixo:
        return _hm(d, fixo["inicio"]), _hm(d, fixo["fim"])
    # Sem almoço cadastrado no painel → do abre ao fecha, sem pausa.
    return None


def _faixas_bloqueadas(d: date, barbeiro: str | None) -> list[tuple[datetime, datetime, str]]:
    """Intervalos do dia em que ninguém marca (ausência/almoço bloqueado no painel)."""
    saida: list[tuple[datetime, datetime, str]] = []
    for b in _bloqueios(d):
        if _eh_dia_inteiro(b):
            continue  # dia inteiro já tratado em expediente / barbeiros_do_dia
        ini_hm = (b.get("hora_inicio") or "").strip()
        fim_hm = (b.get("hora_fim") or "").strip()
        if not ini_hm or not fim_hm:
            continue
        try:
            a1, a2 = _hm(d, ini_hm), _hm(d, fim_hm)
        except ValueError:
            continue
        if a1 >= a2:
            continue
        dono = b.get("barbeiro")
        # NULL = salão todo; senão só aquele barbeiro
        if dono is None or (barbeiro and dono == barbeiro):
            saida.append((a1, a2, b.get("motivo") or "indisponível"))
    return saida


def _ocupados(con, barbeiro, d: date):
    """Confirmados + pendentes + pré-reservas em negociação ocupam o horário."""
    rows = con.execute(
        """SELECT inicio, fim FROM agendamentos
           WHERE salao_id = ? AND barbeiro = ?
             AND status IN ('confirmado', 'pendente') AND inicio LIKE ?""",
        (_sid(), barbeiro, d.isoformat() + "%"),
    ).fetchall()
    faixa = [
        (datetime.strptime(r["inicio"], FMT), datetime.strptime(r["fim"], FMT))
        for r in rows
    ]
    try:
        import time as _time
        temps = con.execute(
            """SELECT inicio, fim FROM reservas_temp
               WHERE salao_id = ? AND barbeiro = ? AND expira_em >= ?
                 AND inicio LIKE ?""",
            (_sid(), barbeiro, _time.time(), d.isoformat() + "%"),
        ).fetchall()
        for r in temps:
            faixa.append(
                (datetime.strptime(r["inicio"], FMT), datetime.strptime(r["fim"], FMT)),
            )
    except Exception:  # noqa: BLE001
        pass
    return faixa


def _sobrepoe(inicio, fim, a1, a2) -> bool:
    return inicio < a2 and fim > a1


def _cabe(inicio, fim, d, ocupados, barbeiro: str | None = None, *, janela=None):
    if janela:
        abre, fecha = _hm(d, janela[0]), _hm(d, janela[1])
    else:
        ef = expediente(d)
        if not ef:
            return False
        abre, fecha = ef
    if inicio < abre or fim > fecha:
        return False
    alm = _intervalo_almoco(d, barbeiro)
    if alm and _sobrepoe(inicio, fim, alm[0], alm[1]):
        return False
    for a1, a2, _motivo in _faixas_bloqueadas(d, barbeiro):
        if _sobrepoe(inicio, fim, a1, a2):
            return False
    if inicio < agora() + timedelta(minutes=15):  # não agenda no passado nem em cima da hora
        return False
    return all(not _sobrepoe(inicio, fim, o_ini, o_fim) for o_ini, o_fim in ocupados)


def por_que_nao_cabe(
    inicio, fim, d, ocupados, barbeiro: str | None = None, ignorar_antecedencia: bool = False,
) -> str | None:
    """Motivo humano se o slot não estiver livre (None = livre)."""
    abre_fecha = expediente(d)
    if not abre_fecha:
        return motivo_fechado(d) or "fechado nesse dia"
    abre, fecha = abre_fecha
    if inicio < abre or fim > fecha:
        return "fora do expediente"
    alm = _intervalo_almoco(d, barbeiro)
    if alm and _sobrepoe(inicio, fim, alm[0], alm[1]):
        return f"almoço ({alm[0].strftime('%H:%M')}–{alm[1].strftime('%H:%M')})"
    for a1, a2, motivo in _faixas_bloqueadas(d, barbeiro):
        if _sobrepoe(inicio, fim, a1, a2):
            return f"{motivo} ({a1.strftime('%H:%M')}–{a2.strftime('%H:%M')})"
    if not ignorar_antecedencia and inicio < agora() + timedelta(minutes=15):
        return "horário já passou ou está muito em cima"
    for o_ini, o_fim in ocupados:
        if _sobrepoe(inicio, fim, o_ini, o_fim):
            return f"já marcado ({o_ini.strftime('%H:%M')}–{o_fim.strftime('%H:%M')})"
    return None


def _ocupados_detalhe(con, barbeiro, d: date) -> list[dict]:
    """Confirmados + pendentes (ocupam o slot e aparecem no detalhe humano)."""
    rows = con.execute(
        """SELECT id, inicio, fim, servico, nome_cliente, telefone, status FROM agendamentos
           WHERE salao_id = ? AND barbeiro = ?
             AND status IN ('confirmado', 'pendente') AND inicio LIKE ?
           ORDER BY inicio""",
        (_sid(), barbeiro, d.isoformat() + "%"),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "inicio": r["inicio"][11:16],
            "fim": r["fim"][11:16],
            "servico": r["servico"],
            "nome_cliente": r["nome_cliente"] or "",
            "telefone": r["telefone"] or "",
            "status": r["status"] or "confirmado",
        }
        for r in rows
    ]


INTERVALOS_PERMITIDOS = (10, 15, 20, 30, 40, 45, 60)


def intervalo_min() -> int:
    """De quantos em quantos minutos a agenda oferece horário (ex.: 30 → 08:00, 08:30, 09:00…)."""
    try:
        v = int(db.obter_config("intervalo_agenda") or 0)
    except (TypeError, ValueError):
        v = 0
    return v if v in INTERVALOS_PERMITIDOS else int(config.INTERVALO_AGENDA)


def salvar_intervalo(minutos) -> int:
    v = int(minutos)
    if v not in INTERVALOS_PERMITIDOS:
        raise ErroAgenda("Intervalo inválido.")
    db.salvar_config("intervalo_agenda", str(v))
    return v


def modo_horarios() -> str:
    """'intervalo' (de X em X min) ou 'manual' (só os horários que o dono digitou)."""
    return "manual" if (db.obter_config("modo_horarios") or "") == "manual" and horarios_manuais() else "intervalo"


def ler_lista_horarios(texto: str) -> list[str]:
    """'8, 8:30, 9h15 10:00' → ['08:00', '08:30', '09:15', '10:00'] (sem repetidos, em ordem)."""
    import re as _re
    saida = set()
    for h, m in _re.findall(r"(?<!\d)([01]?\d|2[0-3])\s*(?:[:hH.]\s*([0-5]\d))?(?!\d)", texto or ""):
        saida.add(f"{int(h):02d}:{m or '00'}")
    return sorted(saida)


def horarios_manuais() -> list[str]:
    return ler_lista_horarios(db.obter_config("horarios_manuais") or "")


def salvar_modo_horarios(modo: str, lista_txt: str = "") -> tuple[str, list[str]]:
    lista = ler_lista_horarios(lista_txt)
    db.salvar_config("horarios_manuais", ",".join(lista))
    modo = "manual" if modo == "manual" and lista else "intervalo"
    db.salvar_config("modo_horarios", modo)
    return modo, lista


def _inicios_do_dia(d: date, abre, fecha, duracao, passo) -> list:
    """Horários de início candidatos: a grade manual (dentro do expediente) ou de passo em passo."""
    if modo_horarios() == "manual":
        out = []
        for hhmm in horarios_manuais():
            t = _hm(d, hhmm)
            if abre <= t and t + duracao <= fecha:
                out.append(t)
        return out
    out, t = [], abre
    while t + duracao <= fecha:
        out.append(t)
        t += passo
    return out


def horario_na_grade(d: date, hora: str) -> bool:
    """No modo manual, só vale início que está na lista do dono."""
    return modo_horarios() != "manual" or hora in horarios_manuais()


def lista_por_periodo(horas: list[str]) -> str:
    """'Manhã: 08:00, 08:30 · Tarde: 13:00 · Noite: 18:30' (só os períodos que têm horário)."""
    grupos = {"Manhã": [], "Tarde": [], "Noite": []}
    for h in horas:
        hh = int(h[:2])
        grupos["Manhã" if hh < 12 else "Tarde" if hh < 18 else "Noite"].append(h)
    return " · ".join(f"{nome}: {', '.join(hs)}" for nome, hs in grupos.items() if hs)


def horarios_livres(data_txt, servico, barbeiro=None, *, janela=None, limite_dias=None):
    """Horários em que o serviço INTEIRO cabe — desconta o que já está marcado.

    Um slot só entra se início+duração não bater em outro atendimento, almoço,
    folga ou fora do expediente. Por isso "todos os vagos" depende do serviço.
    """
    d = ler_data(data_txt)
    servico = achar_servico(servico)
    barbeiro = achar_barbeiro(barbeiro)
    hoje = agora().date()
    teto = config.DIAS_ANTECEDENCIA if limite_dias is None else int(limite_dias)
    if d < hoje:
        raise ErroAgenda("Essa data já passou.")
    if d > hoje + timedelta(days=teto):
        raise ErroAgenda(f"Só abrimos agenda com até {teto} dias de antecedência.")
    disponiveis = barbeiros_para_campanha(d) if janela else barbeiros_do_dia(d)
    if not janela and not expediente(d):
        motivo = motivo_fechado(d)
        return {"data": d.isoformat(), "dia_semana": DIAS_SEMANA[d.weekday()], "fechado": True,
                "mensagem": f"A barbearia não abre nesse dia{f' ({motivo})' if motivo else ''}."}

    preco, mins = servicos()[servico]
    duracao = timedelta(minutes=mins)
    passo = timedelta(minutes=intervalo_min())
    equipe = [barbeiro] if barbeiro else disponiveis
    if barbeiro and barbeiro not in disponiveis:
        return {"data": d.isoformat(), "dia_semana": DIAS_SEMANA[d.weekday()],
                "mensagem": f"{barbeiro} está de folga nesse dia.",
                "outros_barbeiros_no_dia": disponiveis}

    abre, fecha = (_hm(d, janela[0]), _hm(d, janela[1])) if janela else expediente(d)
    livres_por = {}
    ocupados_por = {}
    bloqueios_por = {}
    # Inclui pré-reservas (reservas_temp) — senão dia_todo_vago mente com hold ativo
    faixas_ocupadas = 0
    with db.conexao() as con:
        for b in equipe:
            ocup = _ocupados(con, b, d)
            faixas_ocupadas += len(ocup)
            ocupados_por[b] = _ocupados_detalhe(con, b, d)
            alm = _intervalo_almoco(d, b)
            faixas = _faixas_bloqueadas(d, b)
            bloqueios_por[b] = {
                "almoco": (
                    f"{alm[0].strftime('%H:%M')}–{alm[1].strftime('%H:%M')}" if alm else None
                ),
                "ausencias": [
                    {
                        "inicio": a1.strftime("%H:%M"),
                        "fim": a2.strftime("%H:%M"),
                        "motivo": motivo,
                    }
                    for a1, a2, motivo in faixas
                ],
            }
            livres = [
                t.strftime("%H:%M") for t in _inicios_do_dia(d, abre, fecha, duracao, passo)
                if _cabe(t, t + duracao, d, ocup, b, janela=janela)
            ]
            livres_por[b] = livres

    total_livres = sum(len(v) for v in livres_por.values())
    total_ocupados = sum(len(v) for v in ocupados_por.values())
    # Faixa aberta do dia (primeiro–último livre), útil quando o dia está todo vago
    primeiro = ultimo = None
    for livres in livres_por.values():
        if not livres:
            continue
        if primeiro is None or livres[0] < primeiro:
            primeiro = livres[0]
        if ultimo is None or livres[-1] > ultimo:
            ultimo = livres[-1]
    dia_todo_vago = total_livres > 0 and faixas_ocupadas == 0
    eh_hoje = d == hoje
    agora_hhmm = agora().strftime("%H:%M")
    # Antecedência mínima já aplicada em _cabe (agora + 15 min).
    minimo_hhmm = (agora() + timedelta(minutes=15)).strftime("%H:%M") if eh_hoje else None
    relogio = (
        f"AGORA são {agora_hhmm}. Para HOJE só valem horários em livres_por_barbeiro "
        f"(já sem passado; nada antes de ~{minimo_hhmm}). "
        "NUNCA cite HH:MM que não esteja nessa lista — nem se você citou antes na conversa."
        if eh_hoje
        else f"Dia futuro ({d.strftime('%d/%m')}). Cite só livres_por_barbeiro."
    )
    lista_pronta = {b: lista_por_periodo(h) for b, h in livres_por.items() if h}
    if total_livres == 0:
        mensagem = (
            f"{relogio} "
            f"Não tem horário livre em {DIAS_SEMANA[d.weekday()]} ({d.strftime('%d/%m')}) "
            f"para {servico}. Diga isso ao cliente — não invente horário. "
            "Ofereça outro dia ou entrar_lista_espera."
        )
        como_falar = (
            "Dia lotado: avise sem enrolação e pergunte se quer outro dia "
            "ou entrar na lista de espera."
        )
        texto_para_cliente = (
            f"Em {DIAS_SEMANA[d.weekday()]} ({d.strftime('%d/%m')}) não tem horário "
            f"livre para {servico}. Quer outro dia?"
        )
    elif total_livres == 1:
        unico = next((h for livres in livres_por.values() for h in livres), None)
        mensagem = (
            f"{relogio} "
            f"Só 1 horário livre: {unico}. Informe esse horário e pergunte se serve "
            "(ou se prefere outro dia). Nunca invente outra vaga."
        )
        como_falar = "Só um vago: diga o horário e pergunte se quer esse."
        texto_para_cliente = (
            f"Para {DIAS_SEMANA[d.weekday()]} ({d.strftime('%d/%m')}) só tenho {unico} "
            f"livre para {servico}. Quer esse?"
        )
    else:
        grade = modo_horarios() == "manual"
        ritmo = (" (grade MANUAL do salão — só estes horários existem)"
                 if grade else f", de {intervalo_min()} em {intervalo_min()} min")
        ocup_txt = ""
        if total_ocupados and not dia_todo_vago:
            ocup_txt = (
                " Diga também numa linha curta os horários JÁ OCUPADOS (ocupados_por_barbeiro), "
                "só o horário, NUNCA o nome ou telefone de quem está marcado."
            )
        mensagem = (
            f"{relogio} "
            f"{'Dia todo livre' if dia_todo_vago else f'{total_livres} horário(s) livre(s)'} em "
            f"{DIAS_SEMANA[d.weekday()]} ({d.strftime('%d/%m')}) para {servico}{ritmo}"
            ". MOSTRE TODOS: envie texto_para_cliente OU copie lista_pronta_por_barbeiro "
            "INTEIRA. PROIBIDO resumir, dizer 'por exemplo', citar só 2–3 horários ou "
            "inventar faixa 'das X às Y'. Se o cliente disse 'tanto faz', mostre a de cada "
            "profissional com o nome dele. Depois pergunte qual horário prefere."
            f"{ocup_txt} Horário fora da lista = indisponível, nunca invente vaga."
        )
        como_falar = (
            "Mande texto_para_cliente quase literal (é a grade real do salão). "
            "Mostre todos os horários livres; não resuma em 2–3."
        )
        partes_lista = []
        multi = len(lista_pronta) > 1
        for b, bloco in lista_pronta.items():
            partes_lista.append(f"{b}: {bloco}" if multi else bloco)
        texto_para_cliente = (
            f"Horários livres para {servico} em {DIAS_SEMANA[d.weekday()]} "
            f"({d.strftime('%d/%m')}): {' | '.join(partes_lista)}. Qual prefere?"
        )
    return {
        "data": d.isoformat(),
        "dia_semana": DIAS_SEMANA[d.weekday()],
        "servico": servico,
        "preco": preco,
        "duracao_min": mins,
        "intervalo_min": intervalo_min(),
        "modo_horarios": modo_horarios(),
        "grade_manual": modo_horarios() == "manual",
        "lista_pronta_por_barbeiro": lista_pronta,
        "texto_para_cliente": texto_para_cliente,
        "agora": agora_hhmm if eh_hoje else None,
        "nao_oferecer_antes": minimo_hhmm,
        "livres_por_barbeiro": livres_por,
        "ocupados_por_barbeiro": ocupados_por,
        "bloqueios_por_barbeiro": bloqueios_por,
        "total_livres": total_livres,
        "total_ocupados": total_ocupados,
        "dia_todo_vago": dia_todo_vago,
        "faixa_livre": {"inicio": primeiro, "fim": ultimo} if primeiro else None,
        "mensagem": mensagem,
        "como_falar": como_falar,
        "regra": (
            f"ÚNICA fonte de verdade: livres_por_barbeiro / texto_para_cliente. "
            f"Só entram horários em que '{servico}' ({mins} min) cabe inteiro, "
            "sem bater em atendimento marcado, almoço ou ausência bloqueada"
            + (" e que estejam na grade MANUAL do salão." if modo_horarios() == "manual"
               else ".")
            + " Envie texto_para_cliente (lista completa). "
            "PROIBIDO 'por exemplo' / só 2–3 horários. "
            "Se total_livres=0, diga que não tem vaga. NUNCA invente horário."
        ),
    }


def _minutos_hm(hora: str) -> int:
    h, m = hora.strip().split(":")[:2]
    return int(h) * 60 + int(m)


def checar_horario_pedido(data_txt, hora: str, servico, barbeiro=None) -> dict:
    """Para o dono marcar um cliente: livre? se não, mais próximo + vagos até fechar."""
    try:
        hora_norm = interpretar_hora(hora)["hora"]
    except ErroAgenda:
        try:
            hora_norm = datetime.strptime(str(hora).strip()[:5], "%H:%M").strftime("%H:%M")
        except ValueError as exc:
            raise ErroAgenda("Hora inválida, use HH:MM (ex.: 15:00) ou 1h / 15h.") from exc

    base = horarios_livres(data_txt, servico, barbeiro)
    if base.get("fechado") or "livres_por_barbeiro" not in base:
        return base

    livres_por = base["livres_por_barbeiro"]
    ocupados_por = base.get("ocupados_por_barbeiro") or {}
    pedida = _minutos_hm(hora_norm)
    por_barbeiro = {}
    for b, livres in livres_por.items():
        livre = hora_norm in livres
        ate_fechar = [h for h in livres if _minutos_hm(h) >= pedida]
        # Mais próximo: prefere o próximo livre daí pra frente; senão o último antes.
        mais_proximo = None
        if ate_fechar:
            mais_proximo = ate_fechar[0]
        elif livres:
            mais_proximo = livres[-1]
        if not ate_fechar:
            ate_fechar = list(livres)
        quem = None
        if not livre:
            for o in ocupados_por.get(b) or []:
                ini, fim = _minutos_hm(o["inicio"]), _minutos_hm(o["fim"])
                if ini <= pedida < fim:
                    quem = o
                    break
        por_barbeiro[b] = {
            "livre": livre,
            "hora_pedida": hora_norm,
            "ocupado_com": quem,
            "mais_proximo": mais_proximo,
            "livres_ate_fechar": ate_fechar,
        }

    algum_livre = any(v["livre"] for v in por_barbeiro.values())
    # motivo extra (almoço / ausência) quando não há cliente marcado
    d = ler_data(base["data"])
    mins = int(base["duracao_min"])
    inicio = _hm(d, hora_norm)
    fim = inicio + timedelta(minutes=mins)
    with db.conexao() as con:
        for b, info in por_barbeiro.items():
            if info["livre"] or info.get("ocupado_com"):
                continue
            motivo = por_que_nao_cabe(inicio, fim, d, _ocupados(con, b, d), b)
            info["motivo"] = motivo
    return {
        **{k: base[k] for k in ("data", "dia_semana", "servico", "preco", "duracao_min")},
        "hora_pedida": hora_norm,
        "livre": algum_livre,
        "por_barbeiro": por_barbeiro,
        "mensagem": (
            f"{hora_norm} está livre." if algum_livre else
            f"{hora_norm} NÃO está livre. Diga o motivo (ocupado_com ou motivo) e "
            "ofereça só horários de livres_ate_fechar — não invente."
        ),
        "regra": (
            "Se livre=true, confirme com o dono e use agendar_para_cliente. "
            "Se livre=false, diga QUEM está no horário (ocupado_com) ou o motivo "
            "(almoço/ausência) e ofereça mais_proximo + livres_ate_fechar; "
            "só marque depois que ele aprovar um horário da lista."
        ),
    }


def quem_no_horario(data_txt, hora: str, barbeiro=None) -> dict:
    """Quem está marcado naquele horário (pergunta do dono)."""
    try:
        hora_norm = interpretar_hora(hora)["hora"]
    except ErroAgenda:
        try:
            hora_norm = datetime.strptime(str(hora).strip()[:5], "%H:%M").strftime("%H:%M")
        except ValueError as exc:
            raise ErroAgenda("Hora inválida, use HH:MM (ex.: 15:00) ou 1h / 15h.") from exc
    d = ler_data(data_txt)
    pedida = _minutos_hm(hora_norm)
    barbeiro = achar_barbeiro(barbeiro)
    equipe = [barbeiro] if barbeiro else barbeiros_do_dia(d) or list(barbeiros().keys())
    por = {}
    with db.conexao() as con:
        for b in equipe:
            coincidem = []
            for o in _ocupados_detalhe(con, b, d):
                ini, fim = _minutos_hm(o["inicio"]), _minutos_hm(o["fim"])
                if ini <= pedida < fim:
                    coincidem.append(o)
            por[b] = coincidem
    total = sum(len(v) for v in por.values())
    return {
        "data": d.isoformat(),
        "dia_semana": DIAS_SEMANA[d.weekday()],
        "hora": hora_norm,
        "total": total,
        "por_barbeiro": por,
        "texto": (
            "Ninguém nesse horário." if total == 0 else
            "Use nome_cliente/servico/inicio/fim/telefone para responder ao dono."
        ),
    }


def agendar(telefone, nome_cliente, data_txt, hora, servico, barbeiro=None,
            exceto_ids: set[int] | None = None, status_forcado: str | None = None,
            *, janela=None, limite_dias=None, origem: str = ""):
    d = ler_data(data_txt)
    servico = achar_servico(servico)
    barbeiro = achar_barbeiro(barbeiro)
    try:
        inicio = _hm(d, hora)
    except (ValueError, AttributeError):
        raise ErroAgenda("Hora inválida, use HH:MM.") from None
    hora_norm = inicio.strftime("%H:%M")
    if not janela and not horario_na_grade(d, hora_norm):
        raise ErroAgenda(
            "Esse horário não está na grade de horários do salão. "
            "Ofereça só os da lista (ver_horarios_livres / texto_para_cliente)."
        )
    hoje = agora().date()
    teto = config.DIAS_ANTECEDENCIA if limite_dias is None else int(limite_dias)
    if d < hoje:
        raise ErroAgenda("Essa data já passou.")
    if d > hoje + timedelta(days=teto):
        raise ErroAgenda(f"Só abrimos agenda com até {teto} dias de antecedência.")
    if not janela and not expediente(d):
        raise ErroAgenda("A barbearia não abre nesse dia.")
    preco, minutos = servicos()[servico]
    fim = inicio + timedelta(minutes=minutos)
    candidatos = [barbeiro] if barbeiro else (
        barbeiros_para_campanha(d) if janela else barbeiros_do_dia(d))
    ignorar = {int(x) for x in (exceto_ids or set())}

    # Leituras FORA do BEGIN IMMEDIATE — evita deadlock SQLite (timeout 10s)
    # ao abrir segunda conexão dentro da transação (autonomia/faltas/reservas).
    from barbearia import autonomia
    if status_forcado in ("confirmado", "pendente"):
        status = status_forcado
    else:
        status = "confirmado" if autonomia.confirmacao_automatica() else "pendente"
        try:
            lim = int(autonomia.falta().get("exigir_confirmacao_apos") or 0)
            if lim > 0 and db.faltas_cliente(telefone) >= lim:
                status = "pendente"
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).warning(
                "Falha ao aplicar limiar de faltas em agendar(%s)", telefone, exc_info=True,
            )

    nome_limpo = (nome_cliente or "").strip()
    if not nome_limpo:
        raise ErroAgenda("Falta o nome do cliente. Pergunte o nome antes de marcar.")
    motivos: list[str] = []
    with db.conexao(imediata=True) as con:
        # Mesmo cliente (mesmo número + mesmo nome) não fica com dois horários colados.
        # Nome diferente = está marcando para outra pessoa (filho, amigo) → permite.
        conflito = con.execute(
            """SELECT id, inicio, fim, servico, nome_cliente FROM agendamentos
               WHERE salao_id = ? AND telefone = ? AND status IN ('confirmado','pendente')
                 AND inicio < ? AND fim > ?""",
            (_sid(), telefone, fim.strftime(FMT), inicio.strftime(FMT)),
        ).fetchall()
        for c in conflito:
            if int(c["id"]) in ignorar:
                continue
            if _normalizar(c["nome_cliente"] or "") == _normalizar(nome_limpo):
                raise ErroAgenda(
                    f"Este cliente já tem {c['servico']} marcado em {c['inicio'][8:10]}/"
                    f"{c['inicio'][5:7]} às {c['inicio'][11:]} (#{c['id']}). "
                    "Se ele quer trocar, use remarcar_agendamento; se é para outra pessoa, "
                    "peça o nome dela."
                )
        disp_dia = barbeiros_para_campanha(d) if janela else barbeiros_do_dia(d)
        for b in candidatos:
            if b not in disp_dia:
                continue
            ocup = (
                _ocupados_exceto(con, b, d, ignorar) if ignorar else _ocupados(con, b, d)
            )
            if _cabe(inicio, fim, d, ocup, b, janela=janela):
                cur = con.execute(
                    """INSERT INTO agendamentos
                       (salao_id, telefone, nome_cliente, barbeiro, servico, preco,
                        inicio, fim, status, origem)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (_sid(), telefone, nome_cliente, b, servico, preco,
                     inicio.strftime(FMT), fim.strftime(FMT), status, (origem or "")[:20]),
                )
                novo_id = cur.lastrowid
                con.execute(
                    "DELETE FROM reservas_temp WHERE salao_id = ? AND telefone = ?",
                    (_sid(), telefone),
                )
                resultado = {
                    "ok": True,
                    "id": novo_id,
                    "barbeiro": b,
                    "servico": servico,
                    "data": d.isoformat(),
                    "hora": inicio.strftime("%H:%M"),
                    "preco": preco,
                    "duracao_min": minutos,
                    "salvo_no_app": True,
                    "status": status,
                    "aguarda_aprovacao": status == "pendente",
                    "dia_semana": DIAS_SEMANA[d.weekday()],
                }
                break
            motivo = por_que_nao_cabe(inicio, fim, d, ocup, b)
            if motivo:
                motivos.append(f"{b}: {motivo}")
        else:
            quem = barbeiro or "nenhum barbeiro"
            extra = f" ({'; '.join(motivos)})" if motivos else ""
            raise ErroAgenda(
                f"Esse horário não está livre para {quem}{extra}. "
                "Consulte ver_horarios_livres de novo e só ofereça o que vier na lista."
            )
    # fora do lock: espelha no Google Agenda se o dono conectou a conta
    google_ok = False
    try:
        from barbearia import google_calendar as gcal
        google_ok = bool(gcal.sincronizar_agendamento(novo_id))
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning(
            "Falha ao espelhar agendamento #%s no Google: %s", novo_id, exc,
        )
    resultado["google_agenda"] = google_ok
    return resultado


def agendamentos_futuros(telefone):
    """Confirmados e pendentes (cliente precisa ver o que aguarda aprovação)."""
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, barbeiro, servico, preco, inicio, status FROM agendamentos
               WHERE salao_id = ? AND telefone = ?
                 AND status IN ('confirmado', 'pendente') AND inicio >= ?
               ORDER BY inicio""",
            (_sid(), telefone, agora().strftime(FMT)),
        ).fetchall()
    saida = []
    for r in rows:
        ini = datetime.strptime(r["inicio"], FMT)
        st = r["status"] or "confirmado"
        saida.append({
            "id": r["id"], "barbeiro": r["barbeiro"], "servico": r["servico"],
            "preco": r["preco"], "data": ini.date().isoformat(),
            "dia_semana": DIAS_SEMANA[ini.weekday()], "hora": ini.strftime("%H:%M"),
            "status": st,
            "aguarda_aprovacao": st == "pendente",
        })
    return saida


def cancelar(telefone, agendamento_id):
    sid = _sid()
    with db.conexao(imediata=True) as con:
        row = con.execute(
            """SELECT * FROM agendamentos
               WHERE salao_id = ? AND id = ? AND telefone = ?
                 AND status IN ('confirmado', 'pendente')""",
            (sid, agendamento_id, telefone),
        ).fetchone()
        if not row:
            raise ErroAgenda("Não achei esse agendamento entre os horários desse cliente.")
        con.execute("UPDATE agendamentos SET status = 'cancelado' WHERE salao_id = ? AND id = ?",
                    (sid, agendamento_id))
    try:
        from barbearia import google_calendar as gcal
        gcal.remover_agendamento(agendamento_id)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "cancelado": {"id": row["id"], "servico": row["servico"],
                                      "barbeiro": row["barbeiro"], "inicio": row["inicio"],
                                      "status_anterior": row["status"]}}


def remarcar(telefone, agendamento_id, nova_data, nova_hora, barbeiro=None):
    """Marca o novo horário primeiro; só cancela o antigo se o novo deu certo."""
    with db.conexao() as con:
        row = con.execute(
            """SELECT * FROM agendamentos
               WHERE salao_id = ? AND id = ? AND telefone = ?
                 AND status IN ('confirmado', 'pendente')""",
            (_sid(), agendamento_id, telefone),
        ).fetchone()
    if not row:
        raise ErroAgenda("Não achei esse agendamento entre os horários desse cliente.")
    # Ignora o próprio horário ao checar conflito (senão remarcar no mesmo slot falha).
    # Mantém o status do antigo: com confirmação manual, remarcar não pode
    # cancelar um confirmado e deixar só um pendente no lugar.
    status_antigo = row["status"] if row["status"] in ("confirmado", "pendente") else "confirmado"
    novo = agendar(
        telefone, row["nome_cliente"], nova_data, nova_hora, row["servico"],
        barbeiro or row["barbeiro"],
        exceto_ids={int(agendamento_id)},
        status_forcado=status_antigo,
    )
    try:
        cancelar(telefone, agendamento_id)
    except ErroAgenda:
        # O antigo sumiu no meio (ex.: dono cancelou no painel): desfaz o novo para
        # o cliente não ficar com um horário que a conversa disse que não deu certo.
        novo_id = (novo or {}).get("id") if isinstance(novo, dict) else None
        if novo_id:
            with contextlib.suppress(ErroAgenda):
                cancelar(telefone, novo_id)
        raise
    return {"ok": True, "antigo": row["inicio"], "antigo_barbeiro": row["barbeiro"], "novo": novo}


def editar_agendamento(agendamento_id, *, nome_cliente=None, data=None, hora=None,
                       servico=None, barbeiro=None):
    """Edita um horário existente: renomeia o cliente e/ou muda dia, hora, serviço e profissional.

    Se o 'encaixe' muda (dia/hora/serviço/barbeiro), refaz com a MESMA checagem de conflito do
    agendar (marca o novo, só então apaga o antigo). Se mudou só o nome, é um UPDATE simples.
    """
    ag = obter_agendamento(agendamento_id)
    if not ag or ag.get("status") not in ("confirmado", "pendente"):
        raise ErroAgenda("Agendamento não encontrado ou já resolvido.")
    tel = ag["telefone"]
    novo_nome = (nome_cliente if nome_cliente is not None else ag.get("nome_cliente") or "").strip()
    if not novo_nome:
        raise ErroAgenda("Falta o nome do cliente.")
    novo_serv = achar_servico(servico) if servico else ag["servico"]
    novo_barb = achar_barbeiro(barbeiro) if barbeiro else ag.get("barbeiro")
    nova_data = (data or str(ag["inicio"])[:10]).strip()
    nova_hora = (hora or str(ag["inicio"])[11:16]).strip()
    muda_slot = (
        nova_data != str(ag["inicio"])[:10]
        or nova_hora != str(ag["inicio"])[11:16]
        or novo_serv != ag["servico"]
        or (novo_barb or "") != (ag.get("barbeiro") or "")
    )
    if not muda_slot:
        if novo_nome == (ag.get("nome_cliente") or "").strip():
            return {"ok": True, "id": int(agendamento_id), "sem_mudanca": True}
        with db.conexao(imediata=True) as con:
            con.execute(
                "UPDATE agendamentos SET nome_cliente = ? WHERE salao_id = ? AND id = ?",
                (novo_nome, _sid(), int(agendamento_id)),
            )
        return {"ok": True, "id": int(agendamento_id), "renomeado": True}

    status_antigo = ag["status"] if ag["status"] in ("confirmado", "pendente") else "confirmado"
    novo = agendar(
        tel, novo_nome, nova_data, nova_hora, novo_serv, novo_barb,
        exceto_ids={int(agendamento_id)}, status_forcado=status_antigo,
    )
    try:
        cancelar(tel, agendamento_id)
    except ErroAgenda:
        novo_id = (novo or {}).get("id") if isinstance(novo, dict) else None
        if novo_id:
            with contextlib.suppress(ErroAgenda):
                cancelar(tel, novo_id)
        raise
    return {"ok": True, "id": (novo or {}).get("id"), "remarcado": True, "novo": novo}


# ---------- lista de espera ----------
def entrar_lista_espera(telefone, data_txt, servico, barbeiro=None):
    d = ler_data(data_txt)
    servico = achar_servico(servico)
    barbeiro = achar_barbeiro(barbeiro)
    if d < agora().date():
        raise ErroAgenda("Essa data já passou.")
    with db.conexao() as con:
        ja = con.execute(
            """SELECT id FROM lista_espera WHERE salao_id = ? AND telefone = ? AND data = ?
                 AND servico = ? AND COALESCE(barbeiro,'') = COALESCE(?,'')
                 AND avisado = 0""",
            (_sid(), telefone, d.isoformat(), servico, barbeiro),
        ).fetchone()
        if ja:
            return {"ok": True, "ja_estava": True, "data": d.isoformat(),
                    "servico": servico, "barbeiro": barbeiro}
        con.execute(
            "INSERT INTO lista_espera (salao_id, telefone, data, servico, barbeiro) VALUES (?, ?, ?, ?, ?)",
            (_sid(), telefone, d.isoformat(), servico, barbeiro),
        )
    return {"ok": True, "data": d.isoformat(), "servico": servico, "barbeiro": barbeiro}


def quem_esperava(data_iso, barbeiro):
    """Depois de um cancelamento: quem ainda espera aquele dia e tem horário livre.

    Não marca `avisado` aqui — só depois do WhatsApp sair com sucesso
    (`marcar_lista_espera_avisado`), senão falha de envio silencia a pessoa para sempre.
    """
    sid = _sid()
    with db.conexao() as con:
        rows = con.execute(
            """SELECT * FROM lista_espera WHERE salao_id = ? AND data = ? AND avisado = 0
               AND (barbeiro IS NULL OR barbeiro = ?) ORDER BY id""",
            (sid, data_iso, barbeiro),
        ).fetchall()
    avisar = []
    for r in rows:
        try:
            livres = horarios_livres(r["data"], r["servico"], r["barbeiro"])
        except ErroAgenda:
            continue
        horas = [h for hs in livres.get("livres_por_barbeiro", {}).values() for h in hs]
        if horas:
            avisar.append({
                "id": r["id"],
                "telefone": r["telefone"],
                "data": r["data"],
                "servico": r["servico"],
                "horarios": sorted(set(horas))[:3],
            })
    return avisar


def marcar_lista_espera_avisado(espera_id: int) -> bool:
    """Marca entrada da lista como avisada (idempotente). True se ainda estava pendente."""
    with db.conexao(imediata=True) as con:
        cur = con.execute(
            "UPDATE lista_espera SET avisado = 1 WHERE salao_id = ? AND id = ? AND avisado = 0",
            (_sid(), int(espera_id)),
        )
        return cur.rowcount > 0


# ---------- fidelidade ----------
def fidelidade(telefone):
    meta = config.FIDELIDADE_META
    with db.conexao() as con:
        feitos = con.execute(
            """SELECT COUNT(*) FROM agendamentos WHERE salao_id = ? AND telefone = ?
               AND status = 'confirmado' AND inicio < ?""",
            (_sid(), telefone, agora().strftime(FMT)),
        ).fetchone()[0]
    no_ciclo = feitos % meta
    return {"atendimentos_feitos": feitos, "meta": meta,
            "faltam_para_brinde": meta - no_ciclo, "brinde": config.FIDELIDADE_BRINDE,
            "brinde_disponivel_agora": feitos > 0 and no_ciclo == 0}


# ---------- lembretes ----------
def lembretes_pendentes():
    """Lembretes conforme autonomia: automático + antecedência configurável."""
    try:
        from barbearia import autonomia
        cfg = autonomia.lembrete()
        if cfg.get("modo") != "automatico":
            return []
        ant_min = int(cfg.get("antecedencia_min") or 120)
    except Exception:  # noqa: BLE001
        ant_min = 120
    n = agora()
    sid = _sid()
    saida = []
    with db.conexao() as con:
        rows = con.execute(
            """SELECT * FROM agendamentos WHERE salao_id = ? AND status = 'confirmado' AND inicio > ?
               AND (lembrete_vespera = 0 OR lembrete_proximo = 0)""",
            (sid, n.strftime(FMT)),
        ).fetchall()
        for r in rows:
            ini = datetime.strptime(r["inicio"], FMT)
            falta = ini - n
            tipo = None
            if not r["lembrete_proximo"] and falta <= timedelta(minutes=ant_min):
                tipo = "proximo"
                con.execute(
                    "UPDATE agendamentos SET lembrete_proximo = 1, lembrete_vespera = 1 WHERE salao_id = ? AND id = ?",
                    (sid, r["id"]),
                )
            elif (not r["lembrete_vespera"] and ini.date() == n.date() + timedelta(days=1)
                  and n.hour >= 18 and falta > timedelta(minutes=ant_min)):
                tipo = "vespera"
                con.execute("UPDATE agendamentos SET lembrete_vespera = 1 WHERE salao_id = ? AND id = ?",
                            (sid, r["id"]))
            if tipo and db.aceita_mensagens(r["telefone"]) and not db.eh_sem_bot(r["telefone"]):
                saida.append({
                    "tipo": tipo, "id": r["id"],
                    "telefone": r["telefone"], "nome": r["nome_cliente"],
                    "servico": r["servico"], "barbeiro": r["barbeiro"],
                    "hora": ini.strftime("%H:%M"), "data": ini.strftime("%d/%m"),
                    "dia_semana": DIAS_SEMANA[ini.weekday()],
                })
    return saida


def marcar_lembrete_enviado(agendamento_id: int) -> None:
    with db.conexao() as con:
        con.execute(
            """UPDATE agendamentos
               SET lembrete_proximo = 1, lembrete_vespera = 1
               WHERE salao_id = ? AND id = ?""",
            (_sid(), agendamento_id),
        )


def reabrir_lembrete(agendamento_id: int, tipo: str | None = None) -> None:
    """Se o envio falhar após o claim, devolve a chance de reenviar."""
    with db.conexao() as con:
        if tipo == "vespera":
            con.execute(
                """UPDATE agendamentos SET lembrete_vespera = 0
                   WHERE salao_id = ? AND id = ? AND lembrete_proximo = 0""",
                (_sid(), agendamento_id),
            )
        else:
            # "proximo" também marca vespera=1 no claim
            con.execute(
                """UPDATE agendamentos
                   SET lembrete_proximo = 0, lembrete_vespera = 0
                   WHERE salao_id = ? AND id = ?""",
                (_sid(), agendamento_id),
            )


def reabrir_avaliacao(agendamento_id: int) -> None:
    with db.conexao() as con:
        con.execute(
            """UPDATE agendamentos SET pedido_avaliacao = 0
               WHERE salao_id = ? AND id = ?""",
            (_sid(), agendamento_id),
        )


def marcar_pedido_avaliacao(agendamento_id: int) -> None:
    with db.conexao() as con:
        con.execute(
            """UPDATE agendamentos SET pedido_avaliacao = 1
               WHERE salao_id = ? AND id = ?""",
            (_sid(), agendamento_id),
        )


def obter_para_avaliacao(agendamento_id: int) -> dict | None:
    """Agendamento elegível a pedir avaliação (manual ou automático)."""
    with db.conexao() as con:
        row = con.execute(
            """SELECT * FROM agendamentos
               WHERE salao_id = ? AND id = ? AND status = 'confirmado'""",
            (_sid(), agendamento_id),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        from barbearia import autonomia
        item["link_google"] = (autonomia.pos().get("link_google") or "").strip()
        item["modelo_pos"] = autonomia.pos().get("modelo") or ""
        item["estilo_pos"] = autonomia.pos().get("estilo") or "ia"
    except Exception:  # noqa: BLE001
        item["link_google"] = ""
        item["modelo_pos"] = ""
        item["estilo_pos"] = "ia"
    return item


# ---------- visão do dono ----------
def agenda_do_dia(d: date):
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, inicio, fim, barbeiro, servico, nome_cliente, telefone, preco,
                      status, observacoes, pedido_avaliacao, origem
               FROM agendamentos
               WHERE salao_id = ? AND status IN ('confirmado', 'pendente')
                 AND inicio LIKE ?
               ORDER BY barbeiro, inicio""",
            (_sid(), d.isoformat() + "%"),
        ).fetchall()
    return [dict(r) for r in rows]


def resumo_dias(inicio: date | None = None, dias: int = 7) -> list[dict]:
    """Contagem e total (R$) por dia, a partir de `inicio` (padrão: hoje)."""
    base = inicio or agora().date()
    dias = max(1, min(int(dias), 31))
    sid = _sid()
    saida = []
    with db.conexao() as con:
        for i in range(dias):
            d = base + timedelta(days=i)
            row = con.execute(
                """SELECT
                      COUNT(*) AS n,
                      COALESCE(SUM(CASE WHEN status = 'confirmado' THEN preco ELSE 0 END), 0) AS total
                   FROM agendamentos
                   WHERE salao_id = ? AND status IN ('confirmado', 'pendente')
                     AND inicio LIKE ?""",
                (sid, d.isoformat() + "%"),
            ).fetchone()
            saida.append({
                "data": d,
                "iso": d.isoformat(),
                "dd_mm": d.strftime("%d/%m"),
                "dia_semana": DIAS_SEMANA[d.weekday()],
                "quantidade": int(row["n"] or 0),
                "total": float(row["total"] or 0),
            })
    return saida


# ---------- bloqueios (folga, feriado, ausência por faixa) ----------
def _norm_hm(hora: str | None) -> str | None:
    if hora is None or not str(hora).strip():
        return None
    try:
        return interpretar_hora(str(hora))["hora"]
    except ErroAgenda:
        try:
            return datetime.strptime(str(hora).strip()[:5], "%H:%M").strftime("%H:%M")
        except ValueError as exc:
            raise ErroAgenda("Hora inválida, use HH:MM (ex.: 12:00) ou 1h / 15h.") from exc


def bloquear(data_txt, barbeiro=None, motivo=None, hora_inicio=None, hora_fim=None):
    """Bloqueia dia inteiro OU uma faixa (ausência / fora da barbearia).

    hora_inicio/hora_fim vazios = dia inteiro (folga/feriado).
    Com faixa: só aqueles horários ficam indisponíveis; o resto do dia segue.
    """
    d = ler_data(data_txt)
    barbeiro = achar_barbeiro(barbeiro)
    hi = _norm_hm(hora_inicio)
    hf = _norm_hm(hora_fim)
    if (hi and not hf) or (hf and not hi):
        raise ErroAgenda("Para bloquear um pedaço do dia, informe início e fim (HH:MM).")
    if hi and hf and hi >= hf:
        raise ErroAgenda("O início do bloqueio precisa ser antes do fim.")
    sid = _sid()
    with db.conexao() as con:
        con.execute(
            """INSERT INTO bloqueios (salao_id, data, barbeiro, motivo, hora_inicio, hora_fim)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (sid, d.isoformat(), barbeiro, motivo, hi, hf),
        )
        rows = con.execute(
            """SELECT id, telefone, nome_cliente, barbeiro, servico, inicio, fim FROM agendamentos
               WHERE salao_id = ? AND status = 'confirmado' AND inicio LIKE ?
                 AND (? IS NULL OR barbeiro = ?)""",
            (sid, d.isoformat() + "%", barbeiro, barbeiro),
        ).fetchall()
    afetados = []
    for r in rows:
        if hi and hf:
            a_ini = datetime.strptime(r["inicio"], FMT)
            a_fim = datetime.strptime(r["fim"], FMT)
            if not _sobrepoe(a_ini, a_fim, _hm(d, hi), _hm(d, hf)):
                continue
        afetados.append(dict(r))
    return afetados  # o dono/barbeiro precisa remarcar esses clientes


def desbloquear(data_txt, barbeiro=None, hora_inicio=None, hora_fim=None, bloqueio_id=None):
    """Remove bloqueio. Preferir bloqueio_id; senão data+(barbeiro)+(faixa opcional)."""
    sid = _sid()
    with db.conexao() as con:
        if bloqueio_id is not None:
            n = con.execute(
                "DELETE FROM bloqueios WHERE salao_id = ? AND id = ?",
                (sid, int(bloqueio_id)),
            ).rowcount
            return n
        d = ler_data(data_txt)
        barbeiro = achar_barbeiro(barbeiro)
        hi = _norm_hm(hora_inicio)
        hf = _norm_hm(hora_fim)
        if barbeiro:
            if hi and hf:
                n = con.execute(
                    """DELETE FROM bloqueios WHERE salao_id = ? AND data = ? AND barbeiro = ?
                       AND hora_inicio = ? AND hora_fim = ?""",
                    (sid, d.isoformat(), barbeiro, hi, hf),
                ).rowcount
            else:
                n = con.execute(
                    """DELETE FROM bloqueios WHERE salao_id = ? AND data = ? AND barbeiro = ?
                       AND (hora_inicio IS NULL OR hora_inicio = '')""",
                    (sid, d.isoformat(), barbeiro),
                ).rowcount
        else:
            if hi and hf:
                n = con.execute(
                    """DELETE FROM bloqueios WHERE salao_id = ? AND data = ? AND barbeiro IS NULL
                       AND hora_inicio = ? AND hora_fim = ?""",
                    (sid, d.isoformat(), hi, hf),
                ).rowcount
            else:
                n = con.execute(
                    """DELETE FROM bloqueios WHERE salao_id = ? AND data = ? AND barbeiro IS NULL
                       AND (hora_inicio IS NULL OR hora_inicio = '')""",
                    (sid, d.isoformat()),
                ).rowcount
    return n


def listar_bloqueios_futuros() -> list[dict]:
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, data, barbeiro, motivo, hora_inicio, hora_fim
               FROM bloqueios WHERE salao_id = ? AND data >= ?
               ORDER BY data, COALESCE(hora_inicio, ''), id""",
            (_sid(), agora().date().isoformat()),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- avaliação pós-atendimento ----------
def avaliacoes_pendentes():
    """Pós-atendimento: usa minutos/modo de autonomia (ou ~1h padrão)."""
    try:
        from barbearia import autonomia
        cfg = autonomia.pos()
        if cfg.get("modo") == "off":
            return []
        # automático dispara no worker; manual só pela UI
        if cfg.get("modo") == "manual":
            return []
        ant = timedelta(minutes=int(cfg.get("minutos_apos") or 30))
    except Exception:  # noqa: BLE001
        ant = timedelta(hours=1)
    n = agora()
    sid = _sid()
    saida = []
    with db.conexao() as con:
        rows = con.execute(
            """SELECT * FROM agendamentos WHERE salao_id = ? AND status = 'confirmado' AND pedido_avaliacao = 0
               AND fim <= ? AND fim >= ?""",
            (sid, (n - ant).strftime(FMT), (n - timedelta(days=2)).strftime(FMT)),
        ).fetchall()
        for r in rows:
            con.execute("UPDATE agendamentos SET pedido_avaliacao = 1 WHERE salao_id = ? AND id = ?",
                        (sid, r["id"]))
            if db.aceita_mensagens(r["telefone"]) and not db.eh_sem_bot(r["telefone"]):
                item = {
                    "id": r["id"], "telefone": r["telefone"], "nome": r["nome_cliente"],
                    "barbeiro": r["barbeiro"], "servico": r["servico"],
                }
                try:
                    from barbearia import autonomia
                    item["link_google"] = (autonomia.pos().get("link_google") or "").strip()
                    item["modelo_pos"] = autonomia.pos().get("modelo") or ""
                except Exception:  # noqa: BLE001
                    item["link_google"] = ""
                    item["modelo_pos"] = ""
                saida.append(item)
    return saida


def registrar_avaliacao(telefone, nota, comentario=None):
    nota = int(nota)
    if not 1 <= nota <= 5:
        raise ErroAgenda("A nota precisa ser de 1 a 5.")
    sid = _sid()
    with db.conexao() as con:
        row = con.execute(
            """SELECT id, barbeiro FROM agendamentos WHERE salao_id = ? AND telefone = ?
               AND status = 'confirmado' AND inicio <= ? ORDER BY inicio DESC LIMIT 1""",
            (sid, telefone, agora().strftime(FMT)),
        ).fetchone()
        if not row:
            raise ErroAgenda("Não achei atendimento recente desse cliente para avaliar.")
        con.execute(
            "UPDATE agendamentos SET nota = ?, comentario = ?, "
            "presenca = COALESCE(presenca, 'veio'), "
            "presenca_origem = COALESCE(presenca_origem, 'avaliacao') "
            "WHERE salao_id = ? AND id = ?",
            (nota, comentario, sid, row["id"]),
        )
    return {"ok": True, "barbeiro": row["barbeiro"], "nota": nota}


def resumo_avaliacoes(dias=30):
    desde = (agora() - timedelta(days=dias)).strftime(FMT)
    sid = _sid()
    with db.conexao() as con:
        por_barbeiro = con.execute(
            """SELECT barbeiro, ROUND(AVG(nota), 1) AS media, COUNT(nota) AS total
               FROM agendamentos WHERE salao_id = ? AND nota IS NOT NULL AND inicio >= ?
               GROUP BY barbeiro ORDER BY media DESC""", (sid, desde)).fetchall()
        comentarios = con.execute(
            """SELECT nome_cliente, barbeiro, nota, comentario FROM agendamentos
               WHERE salao_id = ? AND comentario IS NOT NULL AND comentario != '' AND inicio >= ?
               ORDER BY inicio DESC LIMIT 10""", (sid, desde)).fetchall()
    return {"por_barbeiro": [dict(r) for r in por_barbeiro],
            "comentarios": [dict(r) for r in comentarios]}


def confirmar_pendente(agendamento_id: int) -> dict:
    with db.conexao(imediata=True) as con:
        row = con.execute(
            """SELECT * FROM agendamentos
               WHERE salao_id = ? AND id = ? AND status = 'pendente'""",
            (_sid(), agendamento_id),
        ).fetchone()
        if not row:
            raise ErroAgenda("Agendamento pendente não encontrado.")
        ini = datetime.strptime(row["inicio"], FMT)
        fim = datetime.strptime(row["fim"], FMT)
        d = ini.date()
        # Exclui pelo ID (não por horário): outro no mesmo início/fim
        # não pode ser confundido com "eu mesmo".
        ocup = _ocupados_exceto(con, row["barbeiro"], d, {int(agendamento_id)})
        motivo = por_que_nao_cabe(ini, fim, d, ocup, row["barbeiro"], ignorar_antecedencia=True)
        if motivo:
            raise ErroAgenda(
                f"Não dá para confirmar: {motivo}. "
                "Remarque ou cancele este pendente."
            )
        con.execute(
            "UPDATE agendamentos SET status = 'confirmado' WHERE salao_id = ? AND id = ?",
            (_sid(), agendamento_id),
        )
    try:
        from barbearia import google_calendar as gcal
        gcal.sincronizar_agendamento(agendamento_id)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "id": agendamento_id, "status": "confirmado"}


def marcar_falta(agendamento_id: int) -> dict:
    with db.conexao(imediata=True) as con:
        row = con.execute(
            """SELECT * FROM agendamentos
               WHERE salao_id = ? AND id = ? AND status IN ('confirmado', 'pendente')""",
            (_sid(), agendamento_id),
        ).fetchone()
        if not row:
            raise ErroAgenda("Agendamento não encontrado.")
        con.execute(
            "UPDATE agendamentos SET status = 'falta' WHERE salao_id = ? AND id = ?",
            (_sid(), agendamento_id),
        )
    n = db.registrar_falta_cliente(row["telefone"])
    return {"ok": True, "id": agendamento_id, "telefone": row["telefone"],
            "nome": row["nome_cliente"], "faltas": n, "servico": row["servico"],
            "barbeiro": row["barbeiro"]}


# ---------- presença: o cliente veio, faltou ou não foi atendido? ----------
PRESENCAS = ("veio", "faltou", "nao_atendido")


def marcar_presenca(agendamento_id: int, resultado: str, origem: str = "manual") -> dict:
    """Registra o que aconteceu. 'faltou' conta falta do cliente; 'nao_atendido' não conta."""
    if resultado not in PRESENCAS:
        raise ErroAgenda("Resultado inválido.")
    if resultado == "faltou":
        r = marcar_falta(agendamento_id)
        _gravar_presenca(agendamento_id, "faltou", origem)
        return {**r, "presenca": "faltou"}
    with db.conexao(imediata=True) as con:
        row = con.execute(
            """SELECT id, telefone, status, inicio FROM agendamentos
               WHERE salao_id = ? AND id = ? AND status IN ('confirmado', 'pendente')""",
            (_sid(), agendamento_id),
        ).fetchone()
        if not row:
            raise ErroAgenda("Agendamento não encontrado ou já resolvido.")
        if resultado == "veio":
            con.execute(
                "UPDATE agendamentos SET presenca = 'veio', presenca_origem = ?, status = 'confirmado' "
                "WHERE salao_id = ? AND id = ?",
                (origem, _sid(), agendamento_id),
            )
        else:  # nao_atendido: sai da receita e da lista de pendências, sem punir o cliente
            con.execute(
                "UPDATE agendamentos SET presenca = 'nao_atendido', presenca_origem = ?, status = 'cancelado' "
                "WHERE salao_id = ? AND id = ?",
                (origem, _sid(), agendamento_id),
            )
    return {"ok": True, "id": agendamento_id, "telefone": row["telefone"], "presenca": resultado}


def _gravar_presenca(agendamento_id: int, resultado: str, origem: str) -> None:
    with db.conexao() as con:
        con.execute(
            "UPDATE agendamentos SET presenca = ?, presenca_origem = ? WHERE salao_id = ? AND id = ?",
            (resultado, origem, _sid(), agendamento_id),
        )


def presenca_automatica() -> int:
    """Marca 'veio' só onde há PROVA: o cliente já avaliou o atendimento (nota) depois do horário.

    Sem prova, o horário fica pendente para o dono/barbeiro confirmar na agenda.
    """
    with db.conexao() as con:
        cur = con.execute(
            """UPDATE agendamentos SET presenca = 'veio', presenca_origem = 'avaliacao'
               WHERE salao_id = ? AND status = 'confirmado' AND presenca IS NULL
                 AND nota IS NOT NULL AND fim < ?""",
            (_sid(), agora().strftime(FMT)),
        )
        return cur.rowcount or 0


def pendentes_de_presenca(dias: int = 14, barbeiro: str | None = None, limite: int = 40) -> list[dict]:
    """Horários que já passaram e ninguém confirmou se o cliente veio. Do mais antigo ao mais recente."""
    presenca_automatica()
    desde = (agora() - timedelta(days=max(1, min(int(dias), 90)))).strftime(FMT)
    sql = (
        """SELECT id, telefone, nome_cliente, barbeiro, servico, preco, inicio, fim
           FROM agendamentos
           WHERE salao_id = ? AND status = 'confirmado' AND presenca IS NULL
             AND fim < ? AND inicio >= ?"""
    )
    args: list = [_sid(), agora().strftime(FMT), desde]
    if barbeiro:
        sql += " AND barbeiro = ?"
        args.append(barbeiro)
    sql += " ORDER BY inicio LIMIT ?"
    args.append(max(1, min(int(limite), 100)))
    with db.conexao() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def _minutos_do_servico(nome_servico: str) -> int:
    servico = achar_servico(nome_servico)
    return int(servicos()[servico][1])


def _ocupados_exceto(con, barbeiro: str, d: date, exceto_ids: set[int]):
    """Como `_ocupados`, mas ignora os IDs da troca (e pré-reservas)."""
    rows = con.execute(
        """SELECT id, inicio, fim FROM agendamentos
           WHERE salao_id = ? AND barbeiro = ?
             AND status IN ('confirmado', 'pendente') AND inicio LIKE ?""",
        (_sid(), barbeiro, d.isoformat() + "%"),
    ).fetchall()
    faixa = [
        (datetime.strptime(r["inicio"], FMT), datetime.strptime(r["fim"], FMT))
        for r in rows
        if int(r["id"]) not in exceto_ids
    ]
    try:
        import time as _time
        temps = con.execute(
            """SELECT inicio, fim FROM reservas_temp
               WHERE salao_id = ? AND barbeiro = ? AND expira_em >= ?
                 AND inicio LIKE ?""",
            (_sid(), barbeiro, _time.time(), d.isoformat() + "%"),
        ).fetchall()
        for r in temps:
            faixa.append(
                (datetime.strptime(r["inicio"], FMT), datetime.strptime(r["fim"], FMT)),
            )
    except Exception:  # noqa: BLE001
        pass
    return faixa


def trocar_horarios(id_a: int, id_b: int) -> dict:
    """Troca o horário de início (e barbeiro) entre dois ativos; recalcula o fim pela duração do serviço."""
    with db.conexao(imediata=True) as con:
        a = con.execute(
            "SELECT * FROM agendamentos WHERE salao_id = ? AND id = ?",
            (_sid(), id_a),
        ).fetchone()
        b = con.execute(
            "SELECT * FROM agendamentos WHERE salao_id = ? AND id = ?",
            (_sid(), id_b),
        ).fetchone()
        if not a or not b:
            raise ErroAgenda("Um dos horários não foi encontrado.")
        if a["status"] not in ("confirmado", "pendente") or b["status"] not in ("confirmado", "pendente"):
            raise ErroAgenda("Só dá para trocar horários ativos.")
        mins_a = _minutos_do_servico(a["servico"])
        mins_b = _minutos_do_servico(b["servico"])
        ini_a = datetime.strptime(a["inicio"], FMT)
        ini_b = datetime.strptime(b["inicio"], FMT)
        # A vai para o começo (e barbeiro) de B, mantendo a duração do serviço de A
        novo_a_ini, novo_a_barb = ini_b, b["barbeiro"]
        novo_a_fim = novo_a_ini + timedelta(minutes=mins_a)
        novo_b_ini, novo_b_barb = ini_a, a["barbeiro"]
        novo_b_fim = novo_b_ini + timedelta(minutes=mins_b)
        # os dois novos slots não podem se cruzar
        if novo_a_barb == novo_b_barb and _sobrepoe(novo_a_ini, novo_a_fim, novo_b_ini, novo_b_fim):
            raise ErroAgenda(
                "Essa troca não cabe: as durações dos serviços se cruzam no novo horário."
            )
        exceto = {int(id_a), int(id_b)}
        for inicio, fim, barb in (
            (novo_a_ini, novo_a_fim, novo_a_barb),
            (novo_b_ini, novo_b_fim, novo_b_barb),
        ):
            d = inicio.date()
            ocup = _ocupados_exceto(con, barb, d, exceto)
            if not _cabe(inicio, fim, d, ocup, barb):
                raise ErroAgenda(
                    f"Não dá para colocar {barb} em {inicio.strftime('%H:%M')}—"
                    f"{fim.strftime('%H:%M')} (almoço, bloqueio ou outro horário)."
                )
        con.execute(
            """UPDATE agendamentos
               SET inicio = ?, fim = ?, barbeiro = ?
               WHERE salao_id = ? AND id = ?""",
            (novo_a_ini.strftime(FMT), novo_a_fim.strftime(FMT), novo_a_barb, _sid(), id_a),
        )
        con.execute(
            """UPDATE agendamentos
               SET inicio = ?, fim = ?, barbeiro = ?
               WHERE salao_id = ? AND id = ?""",
            (novo_b_ini.strftime(FMT), novo_b_fim.strftime(FMT), novo_b_barb, _sid(), id_b),
        )
    for i in (id_a, id_b):
        try:
            from barbearia import google_calendar as gcal
            gcal.sincronizar_agendamento(i, forcar=True)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "a": id_a, "b": id_b}


def obter_agendamento(agendamento_id: int) -> dict | None:
    with db.conexao() as con:
        row = con.execute(
            "SELECT * FROM agendamentos WHERE salao_id = ? AND id = ?",
            (_sid(), agendamento_id),
        ).fetchone()
        return dict(row) if row else None


def historico_recente(dias: int = 45, *, limite: int = 80) -> list[dict]:
    """Registro do salão: atendidos (já passaram), faltas e cancelados.

    Corte feito continua com status ``confirmado`` depois do horário — não há
    status ``concluido``. Aqui rotulamos o passado confirmado como atendido.
    """
    dias_n = max(1, min(int(dias), 180))
    lim = max(1, min(int(limite), 200))
    agora_s = agora().strftime(FMT)
    desde = (agora() - timedelta(days=dias_n)).strftime(FMT)
    with db.conexao() as con:
        rows = con.execute(
            """SELECT id, telefone, nome_cliente, barbeiro, servico, preco,
                      inicio, fim, status, pedido_avaliacao, nota, presenca
               FROM agendamentos
               WHERE salao_id = ?
                 AND inicio >= ?
                 AND (
                   status IN ('cancelado', 'falta')
                   OR (status = 'confirmado' AND fim < ?)
                 )
               ORDER BY inicio DESC
               LIMIT ?""",
            (_sid(), desde, agora_s, lim),
        ).fetchall()
    saida: list[dict] = []
    for r in rows:
        item = dict(r)
        st = item.get("status") or ""
        if st == "falta":
            item["rotulo"] = "Faltou"
            item["classe"] = "falta"
        elif st == "cancelado":
            item["rotulo"] = "Cancelou"
            item["classe"] = "cancelou"
        elif item.get("presenca") == "veio":
            item["rotulo"] = "Atendido"
            item["classe"] = "atendido"
        else:
            item["rotulo"] = "Falta confirmar"
            item["classe"] = "confirmar"
        saida.append(item)
    return saida


def clientes_sumidos(dias: int = 20) -> list[dict]:
    """Clientes cujo último atendimento confirmado foi há mais de N dias.

    Quem já tem um horário FUTURO (confirmado ou pendente) não entra: já está voltando.
    Devolve também o ticket médio do cliente, para estimar o valor parado.
    """
    agora_txt = agora().strftime(FMT)
    limite = (agora() - timedelta(days=max(1, int(dias)))).strftime(FMT)
    with db.conexao() as con:
        rows = con.execute(
            """SELECT c.telefone, c.nome, c.faltas,
                      MAX(a.inicio) AS ultimo,
                      AVG(a.preco) AS ticket
               FROM clientes c
               JOIN agendamentos a ON a.salao_id = c.salao_id AND a.telefone = c.telefone
               WHERE c.salao_id = ? AND a.status = 'confirmado' AND a.inicio < ?
                 AND NOT EXISTS (
                     SELECT 1 FROM agendamentos f
                     WHERE f.salao_id = c.salao_id AND f.telefone = c.telefone
                       AND f.status IN ('confirmado', 'pendente') AND f.inicio >= ?
                 )
               GROUP BY c.telefone
               HAVING MAX(a.inicio) < ?
               ORDER BY ultimo""",
            (_sid(), limite, agora_txt, limite),
        ).fetchall()
    return [dict(r) for r in rows]


def proximo_do_dia(depois_de_id: int, d: date | None = None) -> dict | None:
    atual = obter_agendamento(depois_de_id)
    if not atual:
        return None
    dia = (d or datetime.strptime(atual["inicio"], FMT).date()).isoformat()
    with db.conexao() as con:
        row = con.execute(
            """SELECT * FROM agendamentos
               WHERE salao_id = ? AND status = 'confirmado' AND inicio LIKE ?
                 AND barbeiro = ? AND inicio > ?
               ORDER BY inicio LIMIT 1""",
            (_sid(), dia + "%", atual["barbeiro"], atual["inicio"]),
        ).fetchone()
        return dict(row) if row else None


def lista_espera_do_dia(d: date) -> list[dict]:
    with db.conexao() as con:
        rows = con.execute(
            """SELECT * FROM lista_espera
               WHERE salao_id = ? AND data = ? AND avisado = 0
               ORDER BY id""",
            (_sid(), d.isoformat()),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- faturamento ----------
def faturamento(inicio: date, fim: date) -> dict:
    """Números do período [inicio, fim] (datas inclusivas).

    realizado = confirmado que já começou; previsto = confirmado/pendente ainda por vir;
    faltas/cancelados mostram o que se perdeu."""
    agora_txt = agora().strftime(FMT)
    with db.conexao() as con:
        rows = con.execute(
            """SELECT barbeiro, servico, preco, inicio, status FROM agendamentos
               WHERE salao_id = ? AND inicio >= ? AND inicio < ?""",
            (_sid(), f"{inicio.isoformat()} 00:00",
             f"{(fim + timedelta(days=1)).isoformat()} 00:00"),
        ).fetchall()
    out = {
        "inicio": inicio.isoformat(), "fim": fim.isoformat(),
        "realizado": 0.0, "qtd_realizado": 0, "previsto": 0.0, "qtd_previsto": 0,
        "faltas": 0, "perdido_faltas": 0.0, "cancelados": 0,
        "por_barbeiro": {}, "por_servico": {}, "por_dia": {},
    }
    d = inicio
    while d <= fim:
        out["por_dia"][d.isoformat()] = 0.0
        d += timedelta(days=1)
    for r in rows:
        st = r["status"] or "confirmado"
        preco = float(r["preco"] or 0)
        if st == "cancelado":
            out["cancelados"] += 1
            continue
        if st == "falta":
            out["faltas"] += 1
            out["perdido_faltas"] += preco
            continue
        if st == "confirmado" and r["inicio"] <= agora_txt:
            out["realizado"] += preco
            out["qtd_realizado"] += 1
            b = out["por_barbeiro"].setdefault(r["barbeiro"], {"qtd": 0, "total": 0.0})
            b["qtd"] += 1
            b["total"] += preco
            sv = out["por_servico"].setdefault(r["servico"], {"qtd": 0, "total": 0.0})
            sv["qtd"] += 1
            sv["total"] += preco
            out["por_dia"][r["inicio"][:10]] = out["por_dia"].get(r["inicio"][:10], 0.0) + preco
        elif st in ("confirmado", "pendente"):
            out["previsto"] += preco
            out["qtd_previsto"] += 1
    out["ticket_medio"] = out["realizado"] / out["qtd_realizado"] if out["qtd_realizado"] else 0.0
    ordenar = lambda m: dict(sorted(m.items(), key=lambda x: -x[1]["total"]))  # noqa: E731
    out["por_barbeiro"] = ordenar(out["por_barbeiro"])
    out["por_servico"] = ordenar(out["por_servico"])
    return out
