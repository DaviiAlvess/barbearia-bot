"""O 'cérebro' do atendimento: junta histórico, IA, ferramentas e humanização.
Funciona com qualquer canal (terminal, WhatsApp...)."""
from __future__ import annotations

import contextlib
import json
import logging
import random
import re
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import timedelta

from barbearia import (
    agenda,
    contexto_conversa,
    db,
    ferramentas,
    guardrails,
    humanizar,
    persona,
    respostas_prontas,
)
from barbearia.ia import ErroIA, _limpar_part

log = logging.getLogger(__name__)

CONVERSA_EXPIRA_HORAS = 6       # depois disso, começa conversa nova (mas lembra do cliente)
PAUSA_PESSOAL_HORAS = 12        # conversa pessoal: o bot fica quieto nesse número por esse tempo
RECADO_JANELA_MIN = 30          # depois de perguntar "quer deixar recado?", espera a resposta por isso
_MOTIVOS_DESVIO = ("Assunto fora da barbearia", "Conversa pessoal", "Insistiu em assunto fora da barbearia")
MAX_HISTORICO = 40              # quantas mensagens guardar por conversa
MAX_RODADAS_FERRAMENTA = 6
PRAZO_TURNO_SEG = 75            # cliente não fica mais que isso esperando (trava = 90s)
MAX_CARACTERES = 1500           # textos maiores são cortados (evita abuso e gasto de IA)
LIMITE_MENSAGENS = 12           # máximo de mensagens por cliente...
JANELA_SEGUNDOS = 60            # ...dentro desta janela
HORARIO_SILENCIO = (21, 8)      # não manda lembrete/avaliação entre 21h e 8h
# Cliente falou e o bot não devolveu texto: retoma em ~1,5 min
FOLLOWUP_SEM_RESPOSTA_SEG = 90
# Papo aberto (bot perguntou e o cliente sumiu): retoma em ~12 min
FOLLOWUP_ABERTO_SEG = 12 * 60
FOLLOWUP_MAX_HORAS = 18
FOLLOWUP_MAX_POR_CICLO = 3         # depois disso, deixa quieto (próximo "oi" reabre)
# Compatível com testes/docs antigos
FOLLOWUP_MIN_HORAS = FOLLOWUP_ABERTO_SEG / 3600

Enviar = Callable[[str, str], None]

# Chave (salão, telefone): o mesmo cliente falando com duas barbearias não divide trava
# nem limite de mensagens entre elas.
_travas: defaultdict[tuple, threading.Lock] = defaultdict(threading.Lock)
_recentes: defaultdict[tuple, deque] = defaultdict(deque)


def _chave(telefone: str) -> tuple:
    try:
        from barbearia import tenancy
        return (tenancy.salao_id(obrigatorio=False), telefone)
    except Exception:  # noqa: BLE001
        return (None, telefone)


def _cortar_historico(hist: list[dict]) -> list[dict]:
    if len(hist) <= MAX_HISTORICO:
        return hist
    hist = hist[-MAX_HISTORICO:]
    # precisa começar numa mensagem de texto do cliente (não numa resposta de ferramenta)
    while hist and not (hist[0]["role"] == "user" and any("text" in p for p in hist[0]["parts"])):
        hist = hist[1:]
    return hist


def _excedeu_limite(telefone: str, agora: float) -> bool:
    fila = _recentes[_chave(telefone)]
    while fila and agora - fila[0] > JANELA_SEGUNDOS:
        fila.popleft()
    fila.append(agora)
    return len(fila) > LIMITE_MENSAGENS


def em_horario_de_silencio() -> bool:
    h = agenda.agora().hour
    inicio, fim = HORARIO_SILENCIO
    return h >= inicio or h < fim


_PALAVRAS_ATENDIMENTO = (
    "horário", "horario", "marcar", "agendar", "corte", "barba", "vaga",
    "disponí", "disponi", "sábado", "sabado", "amanhã", "amanha", "hoje",
    "preço", "preco", "serviço", "servico", "barbeiro", "quando", "às", "as ",
)

_CONFIRMACOES = {
    "sim", "s", "ss", "ssim", "siim", "yes", "pode", "pode sim", "pode ser",
    "fechou", "fecha", "fechado", "blz", "beleza", "show", "ok", "okay", "certo",
    "isso", "isso aí", "isso ai", "uhum", "uhm", "ahm", "confirma", "confirmo",
    "manda", "marca", "pode marcar", "quero sim", "fechou então", "fechou entao",
    "vamos", "bora", "tá", "ta", "tá bom", "ta bom", "tudo bem", "combinado",
    "positivo", "isso mesmo", "exato", "pode ir", "manda ver", "fechado então",
}
_NEGACOES = {
    "nao", "não", "n", "nn", "no", "nop", "negativo", "deixa", "deixa quieto",
    "depois", "agora nao", "agora não", "cancela", "melhor nao", "melhor não",
    "deixa pra depois", "deixa para depois", "só olhando",
    "so olhando", "ainda não", "ainda nao", "vou pensar", "mais tarde",
}


# A IA dizendo que marcou sem a ferramenta ter devolvido ok = cliente vai na hora
# e não tem horário. Isso é o pior defeito possível; checamos no servidor.
_RX_AFIRMA_MARCOU = re.compile(
    r"\b(marquei|agendei|remarquei|reservei|"
    r"(t[aá]|est[aá]|ficou|foi|j[aá] (t[aá]|est[aá]))\s+(tudo\s+)?(marcad|agendad|reservad|remarcad)\w*|"
    r"hor[aá]rio\s+(t[aá]|est[aá]|ficou)\s+confirmad\w*|confirmei\s+(seu|o seu|teu)|"
    r"(seu|teu)\s+(corte|hor[aá]rio|agendamento|atendimento)\s+(t[aá]|est[aá]|ficou)\s+(confirmad|agendad|marcad)\w*|"
    r"\bagendad[oa]!|\bconfirmad[oa]!|te\s+espero\b[^.\n]{0,40}\d{1,2}[:h]\d{0,2})",
    re.I,
)
def _horas_do_texto(txt: str) -> set[str]:
    return {f"{int(h):02d}:{m}" for h, m in re.findall(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", txt or "")}


def _cita_horario_nao_marcado(resposta: str, pendentes: list[dict]) -> bool:
    """A resposta cita um HH:MM que o cliente não tem marcado? (pega 'marquei' para um 2º horário)."""
    citadas = _horas_do_texto(resposta)
    if not citadas:
        return not pendentes
    reais = {str(p.get("hora") or "") for p in pendentes}
    return bool(citadas - reais)


def _base_fatos(hist: list[dict], pendentes: list[dict], inicio_turno: int = 0) -> str:
    """Tudo que é REAL neste turno (ferramentas, conversa, agenda do cliente, expediente).

    O texto que a IA escreveu NESTE turno não conta como prova — é justamente o que se confere.
    """
    partes: list[str] = []
    for i, h in enumerate(hist):
        for p in h.get("parts") or []:
            if p.get("text") and not (i >= inicio_turno and h.get("role") == "model"):
                partes.append(str(p["text"]))
            fr = p.get("functionResponse")
            if fr:
                partes.append(json.dumps(fr.get("response") or {}, ensure_ascii=False, default=str))
    for p in pendentes:
        partes.append(f"{p.get('hora') or ''} R$ {p.get('preco') or ''}")
    hoje = agenda.agora().date()
    for i in range(0, 8):  # abre/fecha de cada dia da semana
        faixa = agenda.expediente(hoje + timedelta(days=i))
        if faixa:
            partes.append(f"{faixa[0]:%H:%M} {faixa[1]:%H:%M}")
    return "\n".join(partes)


def _horas_reais(hist: list[dict], pendentes: list[dict], inicio_turno: int = 0) -> set[str]:
    """Horários que o bot PODE citar: só os que vieram das ferramentas (agenda real),
    dos agendamentos do cliente e do expediente. Hora que só o cliente falou NÃO entra —
    assim o bot nunca confirma/oferece um horário inventado ou que não checou na agenda."""
    from barbearia import guardrails
    textos: list[str] = []
    for h in hist:
        for p in h.get("parts") or []:
            fr = p.get("functionResponse")
            if fr:  # retorno de ferramenta = agenda real (livres, ocupados, marcação, etc.)
                textos.append(json.dumps(fr.get("response") or {}, ensure_ascii=False, default=str))
    for p in pendentes:
        if p.get("hora"):
            textos.append(str(p["hora"]))
    hoje = agenda.agora().date()
    for i in range(0, 8):
        faixa = agenda.expediente(hoje + timedelta(days=i))
        if faixa:
            textos.append(f"{faixa[0]:%H:%M} {faixa[1]:%H:%M}")
    base = "\n".join(textos)
    return {f"{int(h):02d}:{mi}" for h, mi in guardrails._RX_HORA.findall(base)}


_FERRAMENTAS_MARCAM = {"agendar", "remarcar_agendamento", "agendar_para_cliente"}


def _resultado_marcacao(turno: list[dict]) -> str | None:
    """'ok' se alguma marcação deu certo no turno, 'erro' se tentou e falhou, None se nem tentou."""
    estado = None
    for h in turno:
        for p in h.get("parts") or []:
            fr = p.get("functionResponse") or {}
            if fr.get("name") not in _FERRAMENTAS_MARCAM:
                continue
            if (fr.get("response") or {}).get("ok"):
                return "ok"
            estado = "erro"
    return estado


def telefone_dono() -> str:
    """Número do dono = sempre o cadastrado (painel / TELEFONE_DONO), nunca o QR."""
    return db.telefone_dono_cadastrado()


def _eh_dono(telefone: str) -> bool:
    """Compara com o número cadastrado do dono (com/sem 55, com/sem o 9)."""
    dono = telefone_dono()
    if not dono:
        return False
    # Comparação estrita: número completo (nada de casar só pelo final, para um
    # número de outro DDD nunca virar "dono").
    try:
        return db.normalizar_telefone_br(telefone) == db.normalizar_telefone_br(dono)
    except ValueError:
        pass
    a, b = db.normalizar_telefone(telefone), db.normalizar_telefone(dono)
    if a and b:
        return a == b
    # fallback (ex.: testes com TELEFONE_DONO=dono)
    return (telefone or "").strip() == dono


def _dica_resposta_curta(texto: str, *, bloquear_sim: bool = False) -> str | None:
    """Ajuda a IA a interpretar 'sim'/'não' curtos no WhatsApp."""
    t = (texto or "").strip().lower()
    t = t.replace("!", "").replace(".", "").replace(",", "").strip()
    if t in _CONFIRMACOES:
        if bloquear_sim:
            return (
                "[Dica: a última pergunta tinha mais de uma opção. "
                "Esse 'sim' é ambíguo — pergunte qual opção o cliente quer. "
                "Não avance sozinho.]"
            )
        return ("[Dica: o cliente confirmou com uma resposta curta. "
                "Trate como SIM à sua última pergunta e avance (agendar/cancelar/etc.).]")
    if t in _NEGACOES:
        return ("[Dica: o cliente recusou/adiou com resposta curta. "
                "Respeite, não insista; ofereça ajuda depois se fizer sentido.]")
    return None


def _textos_do_historico(hist: list[dict]) -> list[str]:
    textos = []
    for h in hist:
        for p in h.get("parts") or []:
            if "text" in p and p["text"]:
                textos.append(str(p["text"]))
    return textos


def _parece_atendimento_aberto(hist: list[dict]) -> bool:
    """True se a conversa parou no meio (pergunta aberta ou intenção de marcar sem fechar)."""
    if not hist:
        return False
    textos = _textos_do_historico(hist)
    if not textos:
        return False
    ultimo = textos[-1].strip()
    if ultimo.endswith("?"):
        return True
    junto = " ".join(textos).lower()
    if any(p in junto for p in _PALAVRAS_ATENDIMENTO):
        # já agendou nesta conversa? (functionResponse de agendar com ok)
        for h in hist:
            for p in h.get("parts") or []:
                fr = p.get("functionResponse") or {}
                if fr.get("name") == "agendar" and (fr.get("response") or {}).get("ok"):
                    return False
        return True
    return False


def _cliente_aguardando_resposta(hist: list[dict]) -> bool:
    """True se a última fala útil é do cliente (ou o bot travou no meio de uma ferramenta)."""
    for h in reversed(hist or []):
        parts = h.get("parts") or []
        if not parts:
            continue
        so_ferramenta = all(
            ("functionResponse" in p or "functionCall" in p) and "text" not in p
            for p in parts
        )
        if so_ferramenta:
            # functionCall do model sem texto = turno incompleto
            if h.get("role") == "model" and any("functionCall" in p for p in parts):
                return True
            continue
        if h.get("role") == "user" and any((p.get("text") or "").strip() for p in parts):
            return True
        if h.get("role") == "model" and any((p.get("text") or "").strip() for p in parts):
            return False
    return False


_BANCOS_PRONTOS: set[tuple[str, int]] = set()


def _garantir_banco() -> None:
    """Prepara o banco uma vez por arquivo (não a cada mensagem): evita disputar o lock de escrita."""
    import os
    caminho = str(db.CAMINHO_BANCO)
    try:
        chave = (caminho, os.stat(caminho).st_ino) if caminho != ":memory:" else None
    except OSError:
        chave = None
    if chave and chave in _BANCOS_PRONTOS:
        return
    db.criar_tabelas()
    try:
        if caminho != ":memory:":
            _BANCOS_PRONTOS.add((caminho, os.stat(caminho).st_ino))
    except OSError:
        pass


class Atendente:
    def __init__(self, ia, enviar: Enviar | None = None):
        """ia: objeto com .gerar(instrucoes, historico, ferramentas)
        enviar(telefone, texto): canal para mensagens ativas (lembretes, lista de espera, dono)."""
        self.ia = ia
        self._enviar_canal = enviar
        _garantir_banco()

    # ------------------------------------------------------------------
    def enviar(self, telefone: str, texto: str) -> None:
        """Manda mensagem por iniciativa do bot e guarda para dar contexto à próxima resposta."""
        if not self._enviar_canal:
            return
        resultado = self._enviar_canal(telefone, texto)
        # False = foi só pra fila (outbox); o aviso entra quando realmente sair
        if resultado is False:
            return
        if not _eh_dono(telefone):
            db.guardar_aviso(telefone, texto)

    def responder(self, telefone: str, texto: str, atraso_min: int = 0) -> list[str]:
        """Recebe a mensagem do cliente e devolve a lista de balões de resposta.

        `atraso_min` > 0: a mensagem chegou tarde (queda/reinício). O bot pede desculpa uma vez, no
        estilo do salão, e é avisado para conferir a agenda real antes de falar de horário.
        """
        if atraso_min and atraso_min >= 10 and not _eh_dono(telefone):
            texto_ctx = (
                f"[Contexto: esta mensagem do cliente chegou há {atraso_min} min porque a conexão oscilou. "
                "O pedido de desculpa pela demora já é enviado à parte — NÃO repita. Confira a agenda real "
                "(ver_horarios_livres) e nunca ofereça horário que já passou.]\n"
            )
            baloes = self._responder(telefone, texto_ctx + (texto or ""))
            if baloes:
                try:
                    from barbearia import frases
                    desculpa = frases.f("demora_desculpa", telefone=telefone, s="", minutos=atraso_min)
                except Exception:  # noqa: BLE001
                    desculpa = ""
                if desculpa:
                    baloes = [desculpa, *baloes]
            return baloes
        return self._responder(telefone, texto)

    def _quem(self, telefone: str) -> str:
        cli = db.obter_cliente(telefone) or {}
        return (cli.get("nome") or "").strip() or db.nome_whats(telefone) or "Sem nome"

    def _avisar_dono(self, telefone: str, mensagem: str) -> None:
        dono = telefone_dono()
        if not (self.enviar and dono) or db.normalizar_telefone(dono) == db.normalizar_telefone(telefone):
            return
        try:
            self.enviar(dono, mensagem)
        except Exception:  # noqa: BLE001
            log.exception("Falha ao avisar o dono (%s)", telefone)

    def _frase(self, chave: str, telefone: str, padrao: str) -> str:
        try:
            from barbearia import frases
            cli = db.obter_cliente(telefone) or {}
            primeiro = ((cli.get("nome") or "").split() or [""])[0]
            txt = frases.f(chave, telefone=telefone, s=f", {primeiro}" if primeiro else "")
        except Exception:  # noqa: BLE001
            txt = ""
        return (txt or "").strip() or padrao

    def _passar_para_dono(self, telefone: str, texto: str, motivo: str,
                          frase: str = "conversa_pessoal") -> list[str]:
        """Conversa que não é da barbearia: UMA mensagem perguntando se quer deixar recado, avisa o
        dono e para de responder nesse número (a pausa garante que é só uma vez). A próxima mensagem,
        dentro de RECADO_JANELA_MIN, vira recado e vai para o WhatsApp do dono."""
        db.pausar_bot(telefone, time.time() + PAUSA_PESSOAL_HORAS * 3600)
        db.registrar_sinalizacao(telefone, motivo, texto)
        db.salvar_config(f"recado:{telefone}", str(time.time()))
        log.info("%s em %s: perguntei se quer deixar recado; bot pausado %sh", motivo, telefone,
                 PAUSA_PESSOAL_HORAS)
        self._avisar_dono(telefone, (
            f"👤 {self._quem(telefone)} (wa.me/{telefone}) escreveu sobre algo que não é da barbearia:\n"
            f"\"{(texto or '').strip()[:200]}\"\n\n"
            f"Perguntei se quer deixar recado; se deixar, te mando aqui. O bot ficou quieto nesse número "
            f"por {PAUSA_PESSOAL_HORAS}h.\nPara nunca responder esse número: #semchat {telefone}"
        ))
        return [self._frase(frase, telefone,
                            "Isso parece ser um assunto pessoal. Quer deixar um recado? Escreve aqui que eu "
                            "passo pro responsável com seu nome e número.")]

    def _perguntar_assunto(self, telefone: str, texto: str) -> list[str]:
        """Ambíguo (cliente ou conhecido do dono?): pergunta uma vez e espera a resposta."""
        db.salvar_config(f"escolha:{telefone}", str(time.time()))
        log.info("Assunto ambíguo de %s: perguntei se é barbearia ou pessoal", telefone)
        return [self._frase("pergunta_assunto", telefone,
                            "Opa! Você quer falar sobre a barbearia (horário, preço, serviços) ou é um "
                            "assunto pessoal com o responsável?")]

    def _tratar_escolha(self, telefone: str, texto: str) -> list[str] | None:
        """Resposta à pergunta 'barbearia ou pessoal?'. None = segue o atendimento normal."""
        chave = f"escolha:{telefone}"
        marcado = db.obter_config(chave)
        if not marcado:
            return None
        db.apagar_config(chave)
        try:
            if time.time() - float(marcado) > RECADO_JANELA_MIN * 60:
                return None
        except ValueError:
            return None
        if guardrails.assunto_salao(texto) and not guardrails.escolheu_pessoal(texto):
            return None  # é cliente: o atendimento continua com essa mensagem
        if guardrails.escolheu_pessoal(texto) or not (
            guardrails.so_sim(texto) or guardrails.so_saudacao(texto) or guardrails.so_encerra(texto)
        ):
            return self._passar_para_dono(telefone, texto, "Conversa pessoal", frase="recado_oferta")
        return None

    def _tratar_recado(self, telefone: str, texto: str) -> list[str] | None:
        """Se o bot perguntou "quer deixar recado?", esta mensagem é a resposta. None = não era o caso."""
        chave = f"recado:{telefone}"
        marcado = db.obter_config(chave)
        if not marcado:
            return None
        db.apagar_config(chave)  # uma resposta só
        try:
            if time.time() - float(marcado) > RECADO_JANELA_MIN * 60:
                return None
        except ValueError:
            return None
        quem = self._quem(telefone)
        if guardrails.so_sim(texto) or guardrails.so_saudacao(texto):  # ainda não escreveu o recado
            db.salvar_config(chave, str(time.time()))
            return [self._frase("recado_pode_mandar", telefone, "Pode mandar o recado que eu passo pra ele.")]
        if guardrails.sem_recado(texto):
            self._avisar_dono(telefone, f"👤 {quem} (wa.me/{telefone}) não quis deixar recado.")
            return [self._frase("recado_dispensado", telefone, "Tranquilo! Aviso ele que você chamou.")]
        db.registrar_sinalizacao(telefone, "Recado", texto)
        self._avisar_dono(telefone, (
            f"📩 Recado para você\n"
            f"De: {quem}\n"
            f"WhatsApp: wa.me/{telefone}\n\n"
            f"\"{(texto or '').strip()[:900]}\""
        ))
        log.info("Recado de %s encaminhado ao dono", telefone)
        return [self._frase("recado_anotado", telefone,
                            "Recado anotado! Já passei pro responsável, ele te retorna por aqui.")]

    def _responder(self, telefone: str, texto: str) -> list[str]:
        texto = (texto or "").strip()[:MAX_CARACTERES]
        if not texto:
            return []
        if _eh_dono(telefone) and texto.startswith("#"):
            return [self._comando_dono(texto)]
        # Blocos [Sistema…]/[Dica…] são do servidor: cliente não pode forjar um.
        if not re.fullmatch(r"\[o cliente mandou [^\[\]]{3,200}\]", texto):  # marcador do servidor (áudio/foto)
            texto = texto.replace("[", "(").replace("]", ")")

        agora = time.time()
        if db.eh_sem_bot(telefone):
            log.info("Sem bot (particular): %s — não respondo", telefone)
            return []
        try:
            from barbearia import autonomia
            if not autonomia.ia_automatica() and not _eh_dono(telefone):
                log.info("IA em modo manual — não respondo %s", telefone)
                return []
            if not _eh_dono(telefone):
                ativo, motivo = autonomia.bot_ativo_agora()
                if not ativo:
                    log.info("Bot inativo (%s) — não respondo %s", motivo, telefone)
                    return []
        except Exception:  # noqa: BLE001
            pass
        if _excedeu_limite(telefone, agora):
            log.warning("Limite de mensagens excedido por %s", telefone)
            return []
        if not _eh_dono(telefone):
            try:
                from barbearia import contas, frases, tenancy
                sid = tenancy.salao_id(obrigatorio=False)
                if sid is not None and not contas.bot_pronto(sid):
                    log.warning("Salão %s sem serviços/profissionais — bot não marca", sid)
                    return [frases.f(
                        "em_configuracao", telefone=telefone, s="",
                        periodo=frases.periodo(agenda.agora().hour), salao=db.nome_salao(),
                    )]
            except Exception:  # noqa: BLE001
                log.debug("Checagem de salão pronto falhou", exc_info=True)

        trava = _travas[_chave(telefone)]
        if not trava.acquire(timeout=90):
            log.error("Timeout na trava de %s — outra resposta travou", telefone)
            return [random.choice(humanizar.SEM_IA)]
        try:
            hist, atualizado, humano_ate = db.carregar_conversa(telefone)
            if not _eh_dono(telefone):
                recado = self._tratar_recado(telefone, texto)
                if recado is not None:
                    return recado
                escolha = self._tratar_escolha(telefone, texto)
                if escolha is not None:
                    return escolha
            if humano_ate > agora:
                return []  # um atendente humano está cuidando dessa conversa
            conversa_nova = not hist or agora - atualizado > CONVERSA_EXPIRA_HORAS * 3600
            if conversa_nova:
                hist = []

            avisos = db.pegar_avisos(telefone)
            texto_ia = texto
            if avisos:
                texto_ia = (f"[Contexto: antes desta mensagem, você mandou para o cliente: "
                            f"\"{' | '.join(avisos)}\". Ele está respondendo a isso.]\n{texto}")
                conversa_nova = False  # ele está respondendo a nós; não cumprimenta do zero
            pendentes = agenda.agendamentos_futuros(telefone)
            cliente = db.obter_cliente(telefone)
            pacote = contexto_conversa.preparar_turno(
                texto, hist=hist, cliente=cliente, pendentes=pendentes,
            )
            dica = _dica_resposta_curta(
                texto, bloquear_sim=bool(pacote.get("bloquear_sim_curto")),
            )
            if dica:
                texto_ia = f"{dica}\n{texto_ia}"
                conversa_nova = False

            coach = pacote.get("coach")
            if coach:
                texto_ia = f"{coach}\n{texto_ia}"
                # conversa já rolando + pedido concreto → não reabre recepção
                if hist and any(
                    x in coach for x in (
                        "serviço=", "quando=", "hora=", "marcar", "preço", "preco",
                        "TABELA", "OBRIGATÓRIO", "Endereço", "Funcionamento",
                    )
                ):
                    conversa_nova = False

            # Injeções reais (tabela, endereço, etc.) — não dependem da IA chamar ferramenta
            for inj in pacote.get("injecoes") or []:
                tipo = inj.get("tipo")
                corpo = (inj.get("texto") or "").strip()
                if tipo == "tabela":
                    tabela = ferramentas.executar("ver_tabela_servicos", {}, telefone)
                    corpo = (tabela or {}).get("texto") or corpo
                    if not corpo:
                        continue
                    texto_ia = (
                        "[Tabela real já carregada — mostre estes serviços e preços AO CLIENTE "
                        "neste turno, com os valores. Só depois pergunte se quer marcar. "
                        "Não diga \"algum desses\" sem listar.]\n"
                        f"{corpo}\n{texto_ia}"
                    )
                    conversa_nova = False
                    continue
                if tipo == "fidelidade":
                    try:
                        fid = agenda.fidelidade(telefone)
                        if isinstance(fid, dict):
                            corpo = (
                                f"{inj.get('texto', '')}\n"
                                f"Situação deste cliente: {fid}"
                            ).strip()
                    except Exception:  # noqa: BLE001
                        pass
                if not corpo:
                    continue
                rotulo = inj.get("rotulo") or tipo or "Dado real"
                texto_ia = (
                    f"[{rotulo} — use só isto, sem inventar]\n{corpo}\n{texto_ia}"
                )
                conversa_nova = False

            modo_dono = _eh_dono(telefone)
            if not modo_dono and autonomia.ia().get("calar_pessoal", True):
                # Alguém que conhece o dono escrevendo no número do salão: o bot não insiste.
                ja_desviou = guardrails.foi_redirecionamento(_ultima_fala(hist, "model")) or \
                    db.sinalizacao_recente(telefone, _MOTIVOS_DESVIO, 2 * 3600)
                if guardrails.parece_conversa_pessoal(texto):
                    return self._passar_para_dono(telefone, texto, "Conversa pessoal")
                insistiu = ja_desviou and not guardrails.assunto_salao(texto) and not (
                    guardrails.so_encerra(texto) or guardrails.so_saudacao(texto)
                    or guardrails.so_sim(texto) or len(texto.split()) < 3
                )
                if ja_desviou and guardrails.classificar_entrada(texto) == "fora" or insistiu:
                    return self._passar_para_dono(telefone, texto, "Insistiu em assunto fora da barbearia")
                if ja_desviou and guardrails.so_encerra(texto):
                    log.info("Só encerrou depois do aviso (%s) — não respondo", telefone)
                    return []
                if (guardrails.parece_talvez_pessoal(texto) and not ja_desviou
                        and not db.obter_rascunho(telefone)
                        and not db.sinalizacao_recente(telefone, ("Perguntou o assunto",), 6 * 3600)):
                    db.registrar_sinalizacao(telefone, "Perguntou o assunto", texto)
                    return self._perguntar_assunto(telefone, texto)
            if not modo_dono:
                desvio = guardrails.classificar_entrada(texto)
                if desvio:  # não gasta IA nem arrisca: volta pro assunto da barbearia
                    log.warning("Entrada barrada (%s) de %s: %r", desvio, telefone, texto[:120])
                    db.registrar_sinalizacao(
                        telefone, "Tentou mudar as regras" if desvio == "injecao" else "Assunto fora da barbearia",
                        texto,
                    )
                    return [guardrails.resposta_redirecionamento(telefone, desvio)]
            instrucoes = persona.montar(
                cliente,
                db.ultimo_atendimento(telefone),
                conversa_nova,
                pendentes=pendentes,
                modo_dono=modo_dono,
            )
            inicio_turno = len(hist)
            ultima_bot = next(
                (str(p.get("text")) for h in reversed(hist) if h.get("role") == "model"
                 for p in (h.get("parts") or []) if p.get("text")), "",
            )
            ferramentas.iniciar_turno(telefone, texto, ultima_bot)
            hist.append({"role": "user", "parts": [{"text": texto_ia}]})

            try:
                resposta = self._rodar_ia(instrucoes, hist, telefone, modo_dono=modo_dono)
            except ErroIA as e:
                log.error("Falha na IA para %s: %s", telefone, e)
                for aviso in avisos:  # devolve os avisos para não perder o contexto
                    db.guardar_aviso(telefone, aviso)
                err = str(e).lower()
                cota = "429" in err or "quota" in err or "resource_exhausted" in err
                if pacote.get("intencao") == "humano":
                    with contextlib.suppress(Exception):
                        ferramentas.executar("chamar_atendente_humano", {}, telefone, self.enviar)
                baloes = respostas_prontas.baloes_fallback(
                    texto,
                    pacote=pacote,
                    cliente=cliente,
                    pendentes=pendentes,
                    telefone=telefone,
                    cota=cota,
                )
                # Guarda turno do cliente + resposta pronta (continua o papo depois)
                so_cliente = _cortar_historico(hist[: inicio_turno + 1])
                hist_fb = so_cliente + [{"role": "model", "parts": [{"text": "\n\n".join(baloes)}]}]
                db.salvar_conversa(telefone, hist_fb, agora)
                db.marcar_followup(telefone, 0)
                return baloes

            # Disse que marcou mas nada foi marcado → manda a IA corrigir (uma vez).
            res_marc = _resultado_marcacao(hist[inicio_turno:])
            if _RX_AFIRMA_MARCOU.search(resposta or "") and res_marc != "ok" and (
                res_marc == "erro" or _cita_horario_nao_marcado(resposta or "", pendentes)
            ):
                log.warning("IA afirmou marcação sem ok da ferramenta (%s): %r", telefone, resposta)
                db.registrar_sinalizacao(telefone, "IA disse que marcou sem marcar", resposta)
                hist.append({"role": "user", "parts": [{"text": (
                    "[Sistema — invisível ao cliente: você escreveu que o horário está marcado, "
                    "mas a ferramenta agendar NÃO devolveu ok neste turno. Nada foi marcado. "
                    "Se o cliente já confirmou serviço/dia/hora, chame ver_horarios_livres e "
                    "agendar agora. Se não, peça a confirmação. Nunca diga que marcou sem ok.]"
                )}]})
                try:
                    resposta = self._rodar_ia(instrucoes, hist, telefone, modo_dono=modo_dono)
                except ErroIA:
                    resposta = ""
                if _RX_AFIRMA_MARCOU.search(resposta or "") and (
                    _resultado_marcacao(hist[inicio_turno:]) != "ok"
                ):
                    resposta = ("Só confirmando antes de fechar: me fala o serviço, o dia e o "
                                "horário que você quer que eu verifico e marco agora?")
            # Preço/horário que não existe (nem na tabela, nem nas ferramentas, nem na conversa):
            # pede correção uma vez; se insistir, responde com os dados reais (modo reserva).
            if not modo_dono:
                _horas_ok = _horas_reais(hist, pendentes, inicio_turno)
                motivo_fato = guardrails.conferir_fatos(
                    resposta, _base_fatos(hist, pendentes, inicio_turno), horas_ok=_horas_ok)
                if motivo_fato:
                    log.warning("Resposta com fato inventado (%s) %s: %r", motivo_fato, telefone, resposta)
                    db.registrar_sinalizacao(telefone, f"IA inventou: {motivo_fato}", resposta)
                    hist.append({"role": "user", "parts": [{"text": (
                        f"[Sistema — invisível ao cliente: sua resposta citou algo que não existe "
                        f"({motivo_fato}). Use SOMENTE preços da tabela e horários que as ferramentas "
                        f"devolveram (ver_horarios_livres). Reescreva a resposta ao cliente.]"
                    )}]})
                    try:
                        resposta = self._rodar_ia(instrucoes, hist, telefone, modo_dono=modo_dono)
                    except ErroIA:
                        resposta = ""
                    if not resposta or guardrails.conferir_fatos(
                        resposta, _base_fatos(hist, pendentes, inicio_turno),
                        horas_ok=_horas_reais(hist, pendentes, inicio_turno)):
                        so_cliente = hist[: inicio_turno + 1]
                        baloes = respostas_prontas.baloes_fallback(
                            texto, pacote=pacote, cliente=cliente, pendentes=pendentes, telefone=telefone,
                        )
                        db.salvar_conversa(
                            telefone,
                            _cortar_historico(so_cliente)
                            + [{"role": "model", "parts": [{"text": "\n\n".join(baloes)}]}],
                            agora,
                        )
                        db.marcar_followup(telefone, 0)
                        return baloes
            respostas_prontas.limpar_rascunho(telefone)

            apagou = any(
                (p.get("functionResponse") or {}).get("name") == "apagar_meus_dados"
                and ((p.get("functionResponse") or {}).get("response") or {}).get("ok") is not False
                for h in hist[inicio_turno:] for p in h["parts"]
            )
            if not apagou:  # se o cliente pediu para apagar os dados, não guarda nem a conversa
                db.salvar_conversa(telefone, _cortar_historico(hist), agora)
            filtrada = guardrails.sanitizar_resposta(resposta, telefone=telefone)
            if filtrada != resposta:
                db.registrar_sinalizacao(telefone, "Resposta da IA trocada pelo filtro", resposta)
            limpa = humanizar.respeitar_estilo(humanizar.suavizar_tom(filtrada))
            baloes = humanizar.em_baloes(limpa)
            if not baloes:
                # modelo devolveu vazio: resposta pronta da situação
                baloes = respostas_prontas.baloes_fallback(
                    texto, pacote=pacote, cliente=cliente, pendentes=pendentes, telefone=telefone,
                )
                db.marcar_followup(telefone, 0)
                if not apagou:
                    hist_fb = _cortar_historico(hist) + [
                        {"role": "model", "parts": [{"text": "\n\n".join(baloes)}]},
                    ]
                    db.salvar_conversa(telefone, hist_fb, agora)
                return baloes
            return baloes
        finally:
            ferramentas.encerrar_turno(telefone)
            trava.release()

    def _rodar_ia(self, instrucoes: str, hist: list[dict], telefone: str,
                  *, modo_dono: bool = False) -> str:
        decl = ferramentas.declaracoes(modo_dono)
        limite = time.monotonic() + PRAZO_TURNO_SEG
        for _ in range(MAX_RODADAS_FERRAMENTA):
            if time.monotonic() > limite:
                raise ErroIA("Turno passou do prazo — responde no modo reserva")
            conteudo = self.ia.gerar(instrucoes, hist, decl)
            # Guarda campos aceitos pela API (inclui thoughtSignature do functionCall)
            parts = [lp for p in conteudo.get("parts") or [] if (lp := _limpar_part(p))]
            hist.append({"role": "model", "parts": parts})
            chamadas = [p["functionCall"] for p in parts if "functionCall" in p]
            if not chamadas:
                return "".join(p.get("text", "") for p in parts)
            respostas = []
            for c in chamadas:
                resultado = ferramentas.executar(c["name"], c.get("args") or {}, telefone, self.enviar)
                log.info("Ferramenta %s(%s) -> %s", c["name"], c.get("args"), str(resultado)[:200])
                respostas.append({"functionResponse": {"name": c["name"], "response": resultado}})
            hist.append({"role": "user", "parts": respostas})
        raise ErroIA("A IA ficou em loop chamando ferramentas")

    # ------------------------------------------------------------------
    def _comando_dono(self, texto: str) -> str:
        partes = texto.split()
        try:
            return self._executar_comando(partes[0].lower(), partes[1:], texto)
        except (agenda.ErroAgenda, ValueError) as e:
            return f"⚠️ {e}"

    @staticmethod
    def _data_arg(arg: str):
        """Aceita hoje, amanhã, sábado, 25/12, 2026-11-25…"""
        if not arg or arg.lower() == "hoje":
            return agenda.agora().date()
        info = agenda.interpretar_data(arg)
        return agenda.ler_data(info["data"])

    def _formatar_agenda_dia(self, d) -> str:
        itens = agenda.agenda_do_dia(d)
        rotulo = f"{agenda.DIAS_SEMANA[d.weekday()]} {d.strftime('%d/%m')}"
        if not itens:
            return f"📅 {rotulo}: nenhum horário marcado."
        total = sum(i["preco"] or 0 for i in itens)
        linhas = [
            f"{i['inicio'][11:]} {i['barbeiro']}: {i['servico']} - {i['nome_cliente']} (#{i['id']})"
            for i in itens
        ]
        return (f"📅 Agenda {rotulo} ({len(itens)} atendimentos, {db.brl(total)}):\n"
                + "\n".join(linhas))

    def _formatar_agenda_semana(self, dias: int = 7) -> str:
        resumo = agenda.resumo_dias(dias=dias)
        linhas = []
        for r in resumo:
            if r["quantidade"]:
                linhas.append(
                    f"• {r['dia_semana'][:3]} {r['dd_mm']}: "
                    f"{r['quantidade']} · {db.brl(r['total'])}"
                )
            else:
                linhas.append(f"• {r['dia_semana'][:3]} {r['dd_mm']}: —")
        return (
            f"📅 Próximos {dias} dias (use #agenda sábado ou #agenda 25/12 "
            f"para o detalhe):\n" + "\n".join(linhas)
        )

    def _executar_comando(self, cmd: str, args: list[str], texto: str) -> str:
        arg = args[0] if args else ""
        if cmd == "#agenda":
            chave = (arg or "").strip().lower()
            if chave in ("semana", "proximos", "próximos", "7", "7dias"):
                return self._formatar_agenda_semana(7)
            if chave in ("mes", "mês", "30", "30dias"):
                return self._formatar_agenda_semana(30)
            # Sem argumento: dia de hoje + resumo dos próximos com marcações
            if not chave:
                hoje = agenda.agora().date()
                corpo = self._formatar_agenda_dia(hoje)
                outros = [
                    r for r in agenda.resumo_dias(inicio=hoje + timedelta(days=1), dias=6)
                    if r["quantidade"]
                ]
                if outros:
                    dicas = ", ".join(f"{r['dd_mm']} ({r['quantidade']})" for r in outros)
                    corpo += (
                        f"\n\n📌 Outros dias com horário: {dicas}.\n"
                        f"Detalhe: #agenda amanha | #agenda sábado | #agenda semana"
                    )
                else:
                    corpo += "\n\n(Outros dias: #agenda amanha | #agenda sábado | #agenda semana)"
                return corpo
            d = self._data_arg(arg)
            return self._formatar_agenda_dia(d)
        if cmd == "#pausar" and arg:
            db.pausar_bot(arg, time.time() + 12 * 3600)
            return f"⏸️ Bot pausado para {arg} por 12h. Use #bot {arg} para religar."
        if cmd in ("#semchat", "#privado") and arg:
            nome = " ".join(args[1:]) if len(args) > 1 else ""
            db.adicionar_sem_bot(arg, nome)
            return (f"🔕 Sem chat no {db.normalizar_telefone(arg)}"
                    + (f" ({nome})" if nome else "")
                    + ". O bot não responde mais esse número. Painel → Sem chat, ou #comchat.")
        if cmd == "#comchat" and arg:
            if db.remover_sem_bot(arg):
                db.pausar_bot(arg, 0)
                return f"🔔 Chat religado para {db.normalizar_telefone(arg)}. O bot volta a atender."
            return "Esse número não estava na lista sem chat."
        if cmd == "#semchat" and not arg:
            lista = db.listar_sem_bot()
            if not lista:
                return "Nenhum número sem chat. Use: #semchat <telefone> [nome]"
            linhas = [f"• {i['telefone']}" + (f" ({i['nome']})" if i.get("nome") else "") for i in lista]
            return "🔕 Sem chat (bot não responde):\n" + "\n".join(linhas)
        if cmd == "#bot" and arg:
            if db.eh_sem_bot(arg):
                return (f"⚠️ {arg} está em Sem chat (permanente). "
                        f"Use #comchat {arg} para o bot voltar a atender.")
            db.pausar_bot(arg, 0)
            return f"▶️ Bot religado para {arg}."
        if cmd == "#cancelar" and arg.isdigit():
            with db.conexao() as con:
                row = con.execute("SELECT telefone FROM agendamentos WHERE salao_id = ? AND id = ?",
                                  (db._sid(), int(arg))).fetchone()
            if not row:
                return "Não achei esse agendamento."
            r = ferramentas.executar("cancelar_agendamento", {"id": int(arg)}, row["telefone"], self.enviar)
            return "❌ Cancelado." if r.get("ok") else f"Erro: {r.get('erro')}"
        if cmd == "#folga" and len(args) < 2:
            return "Use: #folga <data> <barbeiro>"
        if cmd in ("#fechar", "#folga") and arg:
            d = self._data_arg(arg)
            barbeiro = args[1] if cmd == "#folga" else None
            motivo = " ".join(args[1:] if cmd == "#fechar" else args[2:]) or None
            afetados = agenda.bloquear(d.isoformat(), barbeiro, motivo)
            msg = f"🚫 {d.strftime('%d/%m')} bloqueado para {barbeiro or 'a barbearia'}."
            if afetados:
                msg += "\nAtenção, já tinha gente marcada (remarque com eles):\n" + "\n".join(
                    f"{a['inicio'][11:]} {a['barbeiro']} - {a['nome_cliente']} {a['telefone']} (#{a['id']})"
                    for a in afetados)
            return msg
        if cmd == "#abrir" and arg:
            d = self._data_arg(arg)
            n = agenda.desbloquear(d.isoformat(), args[1] if len(args) > 1 else None)
            return f"✅ {d.strftime('%d/%m')} liberado." if n else "Não tinha bloqueio nesse dia."
        if cmd == "#avaliacoes":
            r = agenda.resumo_avaliacoes()
            if not r["por_barbeiro"]:
                return "⭐ Ainda não tem avaliações nos últimos 30 dias."
            linhas = [f"{b['barbeiro']}: {b['media']}⭐ ({b['total']} avaliações)" for b in r["por_barbeiro"]]
            linhas += [f"• {c['nota']}⭐ {c['barbeiro']}: \"{c['comentario']}\" - {c['nome_cliente']}"
                       for c in r["comentarios"][:5]]
            return "⭐ Últimos 30 dias:\n" + "\n".join(linhas)
        if cmd == "#aviso" and len(args) >= 2:
            numero, mensagem = args[0], texto.split(maxsplit=2)[2]
            self.enviar(numero, mensagem)
            return f"📤 Enviado para {numero}."
        return ("Comandos do dono:\n"
                "#agenda  (hoje + dica dos outros dias)\n"
                "#agenda amanha|sábado|25/12|2026-11-25\n"
                "#agenda semana  (resumo 7 dias)\n"
                "#cancelar <id>\n"
                "#fechar <data> [motivo]  (feriado, reforma...)\n"
                "#folga <data> <barbeiro>\n"
                "#abrir <data> [barbeiro]\n"
                "#avaliacoes\n"
                "#aviso <telefone> <mensagem>\n"
                "#pausar <telefone>  (você assume a conversa por 12h)\n"
                "#bot <telefone>  (religa o bot)\n"
                "#semchat <telefone> [nome]  (particular: bot NÃO responde)\n"
                "#comchat <telefone>  (tira da lista sem chat)\n"
                "#semchat  (lista os números sem chat)")

    # ------------------------------------------------------------------
    def mensagens_programadas(self) -> list[tuple[str, str]]:
        """Lembretes, avaliações, retenção, clube e retomada: [(telefone, texto)]."""
        return [(m["telefone"], m["texto"]) for m in self._programadas_detalhadas()]

    def _programadas_detalhadas(self) -> list[dict]:
        """Itens com meta para reabrir claim se o envio falhar."""
        # De noite: só follow-up urgente se o dono ligou essa automação.
        if em_horario_de_silencio():
            try:
                from barbearia import autonomia
                if not autonomia.followup_automatico():
                    return []
            except Exception:  # noqa: BLE001
                return []
            return [
                {"telefone": t, "texto": x, "tipo": "followup"}
                for t, x in self._followups_esquecidos(
                    somente_urgente=True, incluir_marcacao_aberta=True,
                )
            ]
        saida: list[dict] = []
        for lem in agenda.lembretes_pendentes():
            saida.append({
                "telefone": lem["telefone"],
                "texto": self._texto_lembrete(lem),
                "tipo": "lembrete",
                "id": lem.get("id"),
                "lembrete_tipo": lem.get("tipo"),
            })
        for a in agenda.avaliacoes_pendentes():
            nome = (a["nome"] or "").split(" ")[0]
            txt = ""
            try:
                from barbearia import autonomia
                cfg_pos = autonomia.pos()
                txt = autonomia.montar_aviso(
                    estilo=cfg_pos.get("estilo") or "ia",
                    modelo=a.get("modelo_pos") or cfg_pos.get("modelo") or "",
                    tarefa="Pedir avaliação do atendimento (nota 1 a 5) e, se houver, link do Google.",
                    cliente_ia=self.ia,
                    nome=nome or "cliente",
                    link_google=a.get("link_google") or cfg_pos.get("link_google") or "",
                    barbeiro=a.get("barbeiro") or "",
                    servico=a.get("servico") or "",
                )
            except Exception:  # noqa: BLE001
                txt = ""
            if not (txt or "").strip():
                saud = f", {nome}" if nome else ""
                extra = f"\n{a['link_google']}" if a.get("link_google") else ""
                txt = (
                    f"Oi{saud}! Obrigado pela visita. De 1 a 5, que nota você dá pro "
                    f"atendimento do {a['barbeiro']}?{extra}"
                )
            saida.append({
                "telefone": a["telefone"],
                "texto": txt.strip(),
                "tipo": "avaliacao",
                "id": a.get("id"),
            })
        try:
            from barbearia import autonomia
            for tel, txt in autonomia.convites_retencao_pendentes(cliente_ia=self.ia):
                saida.append({"telefone": tel, "texto": txt, "tipo": "retencao"})
            for tel, txt, mid in autonomia.cobrancas_clube_pendentes(cliente_ia=self.ia):
                # claim no fetch (igual lembrete) evita cobrança duplicada no próximo ciclo
                autonomia.marcar_cobranca_enviada(mid)
                saida.append({
                    "telefone": tel, "texto": txt, "tipo": "clube", "id": mid,
                })
        except Exception:  # noqa: BLE001
            log.exception("Falha ao montar retenção/clube programados")
        try:
            from barbearia import autonomia
            if autonomia.followup_automatico():
                for t, x in self._followups_esquecidos():
                    saida.append({"telefone": t, "texto": x, "tipo": "followup"})
        except Exception:  # noqa: BLE001
            log.exception("Falha ao montar follow-ups")
        return saida

    def _followups_esquecidos(
        self, *, somente_urgente: bool = False, incluir_marcacao_aberta: bool = False,
    ) -> list[tuple[str, str]]:
        """Retoma conversas paradas: sem resposta do bot (urgente) ou papo aberto (mais cedo)."""
        agora = time.time()
        saida = []
        # WhatsApp fora do ar: não cutuca ninguém (a mensagem iria para a fila e sairia em bloco na volta).
        try:
            if db.wa_fora_desde():
                return saida
        except Exception:  # noqa: BLE001
            pass
        # Janela larga; o filtro fino usa FOLLOWUP_SEM_RESPOSTA / FOLLOWUP_ABERTO
        # Só retoma no mesmo aparelho do QR. Se trocou o número, não manda
        # follow-up “do outro chip” pelos clientes antigos.
        wa_agora = ""
        try:
            from barbearia import contas, tenancy
            from barbearia import evolution as evo
            inst = contas.instance_evolution(int(tenancy.salao_id()))
            wa_agora = db.normalizar_telefone(
                evo.numero_conectado(inst) or db.wa_conectado_salvo() or "",
            )
        except Exception:  # noqa: BLE001
            wa_agora = db.wa_conectado_salvo()
        for row in db.conversas_esquecidas(
            agora,
            min_silencio=FOLLOWUP_SEM_RESPOSTA_SEG,
            max_idade=FOLLOWUP_MAX_HORAS * 3600,
        ):
            telefone = row["telefone"]
            if not db.aceita_mensagens(telefone) or db.eh_sem_bot(telefone):
                continue
            wa_conv = db.normalizar_telefone(row.get("wa_numero") or "")
            if wa_conv and wa_agora and wa_conv != wa_agora:
                continue
            try:
                hist = json.loads(row["historico"]) if isinstance(row["historico"], str) else row["historico"]
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            hist = hist or []
            silencio = agora - float(row["atualizado_em"] or 0)
            aguardando = _cliente_aguardando_resposta(hist)
            aberto = _parece_atendimento_aberto(hist)
            ultima_bot = ""
            for h in reversed(hist):
                if h.get("role") != "model":
                    continue
                for p in reversed(h.get("parts") or []):
                    if (p.get("text") or "").strip():
                        ultima_bot = p["text"].strip()
                        break
                if ultima_bot:
                    break
            marcacao_meio = bool(
                aberto and ultima_bot.endswith("?") and any(
                    x in ultima_bot.lower()
                    for x in ("horário", "horario", "barbeiro", "serviço", "servico", "dia", "prefere")
                )
            )
            if somente_urgente and not aguardando and not (incluir_marcacao_aberta and marcacao_meio):
                continue
            if not aguardando and not aberto:
                continue
            # já tem horário marcado: não fica cobrando; o lembrete de agenda cobre
            if agenda.agendamentos_futuros(telefone):
                db.marcar_followup(telefone, agora)
                continue
            # Cliente sem resposta do bot: retoma rápido. Papo aberto / marcação: ~12 min (ou 5 se pergunta de agenda).
            if aguardando and silencio < FOLLOWUP_SEM_RESPOSTA_SEG:
                continue
            limiar_aberto = 5 * 60 if marcacao_meio else FOLLOWUP_ABERTO_SEG
            if not aguardando and silencio < limiar_aberto:
                continue
            cliente = db.obter_cliente(telefone) or {}
            partes_nome = (cliente.get("nome") or "").split()
            nome = partes_nome[0] if partes_nome else ""
            saud = f", {nome}" if nome else ""
            from barbearia import frases
            base = {"s": saud, "nome": nome, "periodo": frases.periodo(agenda.agora().hour),
                    "salao": db.nome_salao(), "ia": persona._nome_assistente()}
            if aguardando:
                texto = frases.f("retomada_sem_resposta", telefone=telefone, **base)
            elif marcacao_meio:
                texto = frases.f("retomada_marcacao", telefone=telefone,
                                 pergunta=ultima_bot.splitlines()[-1], **base)
            else:
                texto = frases.f("retomada_aberta", telefone=telefone, **base)
            db.marcar_followup(telefone, agora)
            saida.append((telefone, texto))
            if len(saida) >= FOLLOWUP_MAX_POR_CICLO:
                break  # o resto sai no próximo ciclo; evita rajada de mensagens de uma vez
        return saida

    def enviar_programadas(self) -> int:
        """Manda lembretes, avaliações e follow-ups. Chame com frequência (ex.: a cada 1 min)."""
        enviados = 0
        for item in self._programadas_detalhadas():
            telefone, texto = item["telefone"], item["texto"]
            try:
                resultado = None
                if self._enviar_canal:
                    resultado = self._enviar_canal(telefone, texto)
                    if resultado is False:
                        # ficou na outbox — ainda conta como aceito; não reabre
                        enviados += 1
                        continue
                    if not _eh_dono(telefone):
                        db.guardar_aviso(telefone, texto)
                enviados += 1
            except Exception:  # noqa: BLE001
                log.exception("Falha ao enviar programada (%s) para %s", item.get("tipo"), telefone)
                self._reabrir_programada(item)
        return enviados

    def _reabrir_programada(self, item: dict) -> None:
        try:
            if item.get("tipo") == "lembrete" and item.get("id"):
                agenda.reabrir_lembrete(int(item["id"]), item.get("lembrete_tipo"))
            elif item.get("tipo") == "avaliacao" and item.get("id"):
                agenda.reabrir_avaliacao(int(item["id"]))
            elif item.get("tipo") == "clube" and item.get("id"):
                from barbearia import autonomia
                autonomia.reabrir_cobranca(int(item["id"]))
        except Exception:  # noqa: BLE001
            log.exception("Falha ao reabrir programada %s", item)

    def _texto_lembrete(self, lembrete: dict) -> str:
        nome = (lembrete["nome"] or "").split(" ")[0]
        try:
            from barbearia import autonomia
            cfg = autonomia.lembrete()
            tarefa = (
                "Lembrete de horário: avise que é amanhã."
                if lembrete.get("tipo") == "vespera"
                else "Lembrete de horário: avise que é hoje / em breve."
            )
            txt = autonomia.montar_aviso(
                estilo=cfg.get("estilo") or "ia",
                modelo=cfg.get("modelo") or "",
                tarefa=tarefa,
                cliente_ia=self.ia,
                nome=nome or "cliente",
                servico=lembrete.get("servico") or "",
                barbeiro=lembrete.get("barbeiro") or "",
                hora=lembrete.get("hora") or "",
                data=lembrete.get("data") or "",
                dia_semana=lembrete.get("dia_semana") or "",
            )
            extras = []
            if cfg.get("incluir_endereco") and db.endereco():
                extras.append(f"📍 {db.endereco()}")
            if (cfg.get("maps_url") or "").strip():
                extras.append((cfg.get("maps_url") or "").strip())
            if extras:
                txt = txt.rstrip() + "\n" + "\n".join(extras)
            if txt.strip():
                return txt.strip()
        except Exception:  # noqa: BLE001
            pass
        saud = f", {nome}" if nome else ""
        servico = lembrete["servico"].lower()
        if lembrete["tipo"] == "vespera":
            return (
                f"Oi{saud}, tudo bem? Passando pra lembrar do seu horário amanhã às "
                f"{lembrete['hora']} com o {lembrete['barbeiro']} ({servico})."
            )
        return (
            f"Oi{saud}! Seu horário com o {lembrete['barbeiro']} é hoje às "
            f"{lembrete['hora']}. Te espero!\n📍 {db.endereco()}"
        )


def _ultima_fala(hist: list, papel: str) -> str:
    for h in reversed(hist):
        if h.get("role") != papel:
            continue
        for p in reversed(h.get("parts") or []):
            t = (p.get("text") or "").strip()
            if t and not t.startswith("[Contexto"):
                return t
    return ""


def listar_conversas_paradas(max_horas: int = FOLLOWUP_MAX_HORAS) -> list[dict]:
    """Conversas que ficaram no meio (cliente sem resposta ou atendimento aberto) para o painel mostrar.

    Não envia nada e não marca nada: é só a lista para o dono ver e, se quiser, chamar na hora.
    """
    agora = time.time()
    saida: list[dict] = []
    for row in db.conversas_esquecidas(agora, min_silencio=300, max_idade=max_horas * 3600):
        telefone = row["telefone"]
        if db.eh_sem_bot(telefone) or _eh_dono(telefone):
            continue
        try:
            hist = json.loads(row["historico"]) if isinstance(row["historico"], str) else row["historico"]
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        hist = hist or []
        aguardando = _cliente_aguardando_resposta(hist)
        aberto = _parece_atendimento_aberto(hist)
        if not aguardando and not aberto:
            continue
        if agenda.agendamentos_futuros(telefone):
            continue
        cliente = db.obter_cliente(telefone) or {}
        saida.append({
            "telefone": telefone,
            "nome": (cliente.get("nome") or "").strip(),
            "silencio_min": int((agora - float(row["atualizado_em"] or 0)) // 60),
            "motivo": "Cliente esperando resposta" if aguardando else "Atendimento ficou no meio",
            "cliente_disse": _ultima_fala(hist, "user")[:140],
            "bot_disse": _ultima_fala(hist, "model")[:140],
        })
    saida.sort(key=lambda x: x["silencio_min"])
    return saida


def texto_retomada(telefone: str) -> str:
    """Mensagem de retomada no estilo do salão (sem IA), para o botão "Chamar agora"."""
    from barbearia import frases
    cliente = db.obter_cliente(telefone) or {}
    partes = (cliente.get("nome") or "").split()
    nome = partes[0] if partes else ""
    base = {"s": f", {nome}" if nome else "", "nome": nome, "periodo": frases.periodo(agenda.agora().hour),
            "salao": db.nome_salao(), "ia": persona._nome_assistente()}
    return frases.f("retomada_sem_resposta", telefone=telefone, **base)
