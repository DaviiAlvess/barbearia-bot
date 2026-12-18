"""Defeitos corrigidos: datas/horas/serviços que o cliente fala, privacidade das
ferramentas do dono, marcação dupla, IA dizendo que marcou sem marcar e o modo
reserva (sem Gemini) marcando horário de verdade."""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_bot import SABADO, TEL, FakeIA, ambiente  # noqa: E402,F401

from barbearia import agenda, contexto_conversa, db, ferramentas, respostas_prontas  # noqa: E402
from barbearia.atendente import Atendente  # noqa: E402
from barbearia.ia import ErroIA  # noqa: E402


@pytest.fixture(autouse=True)
def _sem_rascunho(monkeypatch):
    from barbearia import frases
    # sorteio previsível: sempre a primeira versão ainda não usada
    monkeypatch.setattr(frases.random, "choice", lambda xs: xs[0])
    frases._ultima.clear()
    respostas_prontas._rascunhos.clear()
    yield
    respostas_prontas._rascunhos.clear()


# ---------------- como o cliente fala ----------------
@pytest.mark.parametrize("fala,data", [
    ("amnh", "2026-11-20"), ("pra amanhã", "2026-11-20"), ("dia 25", "2026-11-25"),
    ("25", "2026-11-25"), ("próxima sexta", "2026-11-20"), ("no sábado", SABADO),
    ("daqui 2 dias", SABADO), ("fim de semana", SABADO), ("25/11 às 15h", "2026-11-25"),
    ("quinta que vem", "2026-11-26"), ("dia 5", "2026-12-05"),
])
def test_datas_faladas(fala, data):
    assert agenda.interpretar_data(fala)["data"] == data


@pytest.mark.parametrize("fala", ["ontem", "semana que vem", "quando", "31/02"])
def test_datas_vagas_ou_passadas_pedem_esclarecimento(fala):
    with pytest.raises(agenda.ErroAgenda):
        agenda.interpretar_data(fala)


@pytest.mark.parametrize("fala,hora", [
    ("10 e meia", "10:30"), ("2 e 15", "14:15"), ("quinze horas", "15:00"),
    ("9h30", "09:30"), ("meio dia e meia", "12:30"), ("às 4", "16:00"),
    ("8 da noite", "20:00"), ("16hrs", "16:00"),
])
def test_horas_faladas(fala, hora):
    assert agenda.interpretar_hora(fala)["hora"] == hora


@pytest.mark.parametrize("fala,servico", [
    ("corte+barba", "Corte + Barba"), ("Corte Barba", "Corte + Barba"),
    ("barba e cabelo", "Corte + Barba"), ("cabelo", "Corte"), ("degradê", "Corte"),
    ("cort", "Corte"), ("brba", "Barba"), ("sobrancelhas", "Sobrancelha"),
    ("platinado", "Luzes / Platinado"), ("acabamento", "Pezinho (acabamento)"),
])
def test_servicos_falados(fala, servico):
    assert agenda.achar_servico(fala) == servico


@pytest.mark.parametrize("fala,barbeiro", [
    ("Rafa", "Rafael"), ("com o Diego", "Diego"), ("tanto faz", None), ("qualquer um", None),
])
def test_barbeiro_falado(fala, barbeiro):
    assert agenda.achar_barbeiro(fala) == barbeiro


@pytest.mark.parametrize("texto,hora", [
    ("quero marcar dia 1/12", None), ("quero uma barba", None), ("tenho 2 filhos", None),
    ("sábado 10 e meia", "10:30"), ("pode ser 2 da tarde", "14:00"), ("15h", "15:00"),
])
def test_coach_nao_inventa_hora(texto, hora):
    assert contexto_conversa._achar_hora(texto) == hora


@pytest.mark.parametrize("texto,intencao", [
    ("quero cancelar", "cancelar"), ("quero remarcar", "remarcar"),
    ("dá pra trocar o horário pra sábado?", "remarcar"), ("não vou poder ir", "imprevisto"),
    ("vou atrasar 10 min", "atraso"), ("qual o valor da barba", "preco"),
    ("aceita cartão?", "pagamento"), ("é pra outra pessoa", "geral"),
    ("quero falar com o dono", "humano"), ("que horas é meu horário?", "consultar"),
])
def test_intencoes(texto, intencao):
    assert contexto_conversa._intencao(contexto_conversa._sem_acento(texto)) == intencao


# ---------------- privacidade ----------------
def test_cliente_nao_ve_agenda_dos_outros():
    ferramentas.executar("agendar", {"nome_cliente": "Ana", "data": SABADO, "hora": "10:00",
                                     "servico": "Corte"}, "5511900000001")
    r = ferramentas.executar("quem_no_horario", {"data": SABADO, "hora": "10:00"}, TEL)
    assert "erro" in r and "Ana" not in str(r)
    r = ferramentas.executar("checar_horario", {"data": SABADO, "hora": "10:00",
                                                "servico": "Corte"}, TEL)
    assert "erro" in r
    nomes = {d["name"] for d in ferramentas.declaracoes(False)}
    assert not nomes & ferramentas.SO_DONO


def test_ia_do_cliente_nao_recebe_ferramentas_do_dono():
    ia = FakeIA(["Oi! Qual seu nome?"])
    recebidas = []
    gerar = ia.gerar
    ia.gerar = lambda i, h, f: (recebidas.append({d["name"] for d in f}), gerar(i, h, f))[1]
    Atendente(ia).responder(TEL, "oi")
    assert recebidas and not recebidas[0] & ferramentas.SO_DONO


# ---------------- marcação ----------------
def test_mesmo_cliente_nao_fica_com_dois_horarios_colados():
    base = {"data": SABADO, "hora": "10:00", "servico": "Corte"}
    assert ferramentas.executar("agendar", {**base, "nome_cliente": "Davi"}, TEL)["ok"]
    r = ferramentas.executar("agendar", {**base, "nome_cliente": "Davi", "hora": "10:15"}, TEL)
    assert "já tem" in r["erro"]
    # outra pessoa (filho) pelo mesmo número pode
    assert ferramentas.executar("agendar", {**base, "nome_cliente": "Davi Jr"}, TEL)["ok"]


def test_agendar_sem_nome_pede_nome():
    r = ferramentas.executar("agendar", {"nome_cliente": "", "data": SABADO, "hora": "10:00",
                                         "servico": "Corte"}, TEL)
    assert "nome" in r["erro"].lower()


def test_cancelar_aceita_id_com_hashtag_ou_sem_id():
    r = ferramentas.executar("agendar", {"nome_cliente": "Davi", "data": SABADO, "hora": "10:00",
                                         "servico": "Corte"}, TEL)
    assert ferramentas.executar("cancelar_agendamento", {"id": f"#{r['id']}"}, TEL)["ok"]
    ferramentas.executar("agendar", {"nome_cliente": "Davi", "data": SABADO, "hora": "11:00",
                                     "servico": "Corte"}, TEL)
    assert ferramentas.executar("cancelar_agendamento", {}, TEL)["ok"]


def test_lista_de_espera_nao_duplica():
    a = ferramentas.executar("entrar_lista_espera", {"data": SABADO, "servico": "Corte"}, TEL)
    b = ferramentas.executar("entrar_lista_espera", {"data": SABADO, "servico": "corte"}, TEL)
    assert a["ok"] and b.get("ja_estava")
    with db.conexao() as con:
        assert con.execute("SELECT COUNT(*) FROM lista_espera").fetchone()[0] == 1


def test_falha_interna_de_ferramenta_nao_derruba_conversa(monkeypatch):
    monkeypatch.setattr(agenda, "fidelidade", lambda t: 1 / 0)
    r = ferramentas.executar("ver_fidelidade", {}, TEL)
    assert "erro" in r


# ---------------- IA dizendo que marcou sem marcar ----------------
def test_ia_que_mente_que_marcou_e_corrigida():
    ia = FakeIA([
        "Pronto Davi, marquei seu corte sábado às 10:00!",   # mentira: não chamou agendar
        ("agendar", {"nome_cliente": "Davi", "data": SABADO, "hora": "10:00", "servico": "Corte"}),
        "Fechado! Corte sábado às 10:00 com o Rafael.",
    ])
    import time
    db.salvar_conversa(TEL, [
        {"role": "user", "parts": [{"text": "quero corte sábado às 10h"}]},
        {"role": "model", "parts": [{"text": "Tenho Corte sábado às 10:00 com o Rafael. Posso marcar no seu nome, Davi?"}]},
    ], time.time())
    baloes = Atendente(ia).responder(TEL, "sim, pode marcar")
    assert "Fechado" in " ".join(baloes)
    assert len(agenda.agendamentos_futuros(TEL)) == 1
    # a correção foi pedida à IA
    assert any("NÃO devolveu ok" in str(h) for h in ia.chamadas[1][1])


def test_ia_que_insiste_na_mentira_vira_pergunta_segura():
    ia = FakeIA(["Tá marcado, sábado 10:00!", "Já está agendado sim!"])
    baloes = Atendente(ia).responder(TEL, "marca aí")
    texto = " ".join(baloes)
    assert "marcado" not in texto.lower() and "confirm" in texto.lower()
    assert agenda.agendamentos_futuros(TEL) == []


def test_resposta_sobre_horario_existente_nao_e_tratada_como_mentira():
    ferramentas.executar("agendar", {"nome_cliente": "Davi", "data": SABADO, "hora": "10:00",
                                     "servico": "Corte"}, TEL)
    ia = FakeIA(["Seu corte tá marcado sábado às 10:00 com o Rafael."])
    baloes = Atendente(ia).responder(TEL, "que horas é meu horário?")
    assert "10:00" in " ".join(baloes) and len(ia.chamadas) == 1


# ---------------- sem Gemini: marca de verdade ----------------
class IAFora:
    def gerar(self, *a, **k):
        raise ErroIA("HTTP 503: indisponível")


class IASemCota:
    def gerar(self, *a, **k):
        raise ErroIA("HTTP 429: RESOURCE_EXHAUSTED quota")


@pytest.mark.parametrize("ia", [IAFora(), IASemCota()])
def test_sem_ia_o_cliente_ainda_consegue_marcar(ia):
    at = Atendente(ia)
    r1 = " ".join(at.responder(TEL, "quero marcar um corte sábado"))
    assert "08:00" in r1 and "?" in r1          # horários reais da agenda
    r2 = " ".join(at.responder(TEL, "10 e meia"))
    assert "10:30" in r2 and "nome" in r2.lower()
    r3 = " ".join(at.responder(TEL, "Davi"))
    assert "Fechado" in r3 and "10:30" in r3
    futuros = agenda.agendamentos_futuros(TEL)
    assert len(futuros) == 1 and futuros[0]["hora"] == "10:30"
    assert db.obter_cliente(TEL)["nome"] == "Davi"


def test_sem_ia_cliente_conhecido_confirma_com_sim():
    db.salvar_cliente(TEL, nome="Davi")
    at = Atendente(IAFora())
    r1 = " ".join(at.responder(TEL, "tem barba sábado às 15h?"))
    assert "15:00" in r1
    r2 = " ".join(at.responder(TEL, "sim"))
    assert "Fechado" in r2
    assert agenda.agendamentos_futuros(TEL)[0]["servico"] == "Barba"


def test_sem_ia_horario_ocupado_oferece_os_mais_proximos():
    for i, tel in enumerate(("5571900000001", "5571900000002")):
        ferramentas.executar("agendar", {"nome_cliente": f"C{i}", "data": SABADO,
                                         "hora": "10:00", "servico": "Corte"}, tel)
    r = " ".join(Atendente(IAFora()).responder(TEL, "corte sábado 10h"))
    assert "ocupado" in r and "09:30" in r and "10:30" in r


def test_sem_ia_dia_fechado():
    r = " ".join(Atendente(IAFora()).responder(TEL, "quero corte domingo"))
    assert "não abre" in r


# ---------------- WhatsApp ----------------
def test_rajada_de_mensagens_vira_uma_resposta(monkeypatch):
    import threading

    import bot_whatsapp
    recebidos = []
    monkeypatch.setattr(bot_whatsapp, "AGRUPAR_SEG", 0.3)
    monkeypatch.setattr(bot_whatsapp, "processar", lambda n, t, s, i, **k: recebidos.append(t))
    ts = [threading.Thread(target=bot_whatsapp.agrupar_e_processar, args=(TEL, m, 1, "x"))
          for m in ("oi", "quero marcar", "sábado 15h")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(recebidos) == 1
    assert all(m in recebidos[0] for m in ("oi", "quero marcar", "sábado 15h"))


@pytest.mark.parametrize("msg,texto", [
    ({"ephemeralMessage": {"message": {"conversation": "quero marcar"}}}, "quero marcar"),
    ({"viewOnceMessageV2": {"message": {"imageMessage": {"caption": "esse corte"}}}},
     "esse corte"),
    ({"editedMessage": {"message": {"protocolMessage": {
        "editedMessage": {"conversation": "sábado 15h"}}}}}, "sábado 15h"),
    ({"reactionMessage": {"text": "👍"}}, None),
])
def test_mensagens_embrulhadas_do_whatsapp(msg, texto):
    from barbearia import evolution
    assert evolution.extrair_texto_mensagem(msg) == texto


def test_salao_sem_chave_gemini_ainda_atende(monkeypatch):
    import bot_whatsapp
    from barbearia import contas
    monkeypatch.setattr(contas, "gemini_api_key", lambda *a, **k: "")
    at = bot_whatsapp._atendente(1, "barbearia")
    r = " ".join(at.responder(TEL, "corte sábado às 9"))
    assert "09:00" in r


def test_audio_sem_ia_pede_para_escrever():
    r = " ".join(Atendente(IAFora()).responder(
        TEL, "[o cliente mandou um áudio que você não consegue ouvir; peça com jeito para escrever]"))
    assert "áudio" in r and ("escreve" in r or "escrito" in r)


def test_gemini_fora_do_ar_desiste_rapido(monkeypatch):
    import time

    import requests

    from barbearia import ia as ia_mod

    def cai(*a, **k):
        time.sleep(0.05)
        raise requests.ConnectionError("sem rede")

    monkeypatch.setattr(ia_mod.requests, "post", cai)
    monkeypatch.setattr(ia_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(ia_mod, "PRAZO_TOTAL_SEG", 3.5)
    t0 = time.monotonic()
    with pytest.raises(ErroIA):
        ia_mod.Gemini(api_key="x").gerar("i", [{"role": "user", "parts": [{"text": "oi"}]}], [])
    assert time.monotonic() - t0 < 5


# ---------------- painel ----------------
def test_brl_padrao_brasileiro():
    assert db.brl(35) == "R$ 35,00" and db.brl(1234.5) == "R$ 1.234,50" and db.brl(None) == "R$ 0,00"


def test_confirm_com_apostrofo_nao_quebra_botao():
    import painel
    js = painel._js("D'Ávila")
    assert "'" not in js and "&quot;" in js


def test_telefone_bonito():
    import painel
    assert painel._tel_bonito("5575999990000") == "(75) 99999-0000"
    assert painel._tel_bonito("557533334444") == "(75) 3333-4444"


def test_api_horarios_livres_do_painel(monkeypatch):
    from fastapi.testclient import TestClient
    from test_bot import _login_painel

    import painel
    c = _login_painel(TestClient(painel.app))
    j = c.get("/api/horarios-livres", params={"data": SABADO, "servico": "Corte",
                                              "barbeiro": "Rafael"}).json()
    assert j["horarios"][0] == "08:00" and "12:00" not in j["horarios"]
    j = c.get("/api/horarios-livres", params={"data": "2026-11-22", "servico": "Corte"}).json()
    assert j["horarios"] == []
    assert TestClient(painel.app).get("/api/horarios-livres", follow_redirects=False).status_code in (
        303, 401)


def test_painel_marca_cliente_de_balcao_sem_whatsapp(monkeypatch):
    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    from barbearia import operacao
    c = _login_painel(TestClient(painel.app))
    r = _post(c, "/agendar", data={"data": SABADO, "hora": "09:00", "servico": "Corte",
                                 "barbeiro": "Rafael", "nome_cliente": "Seu Zé", "telefone": "",
                                 "voltar_data": SABADO}, follow_redirects=False)
    assert "ok=marcado" in r.headers["location"]
    item = agenda.agenda_do_dia(agenda.ler_data(SABADO))[0]
    assert db.telefone_ficticio(item["telefone"])
    assert "sem WhatsApp" in c.get(f"/?data={SABADO}").text
    # nunca tenta mandar mensagem para esse número
    monkeypatch.setattr(operacao.evo, "estado_conexao", lambda *a: 1 / 0)
    assert operacao.enviar_ou_enfileirar(item["telefone"], "oi", instance="x", salao_id=1)


def test_painel_aceita_whatsapp_com_mascara():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    c = _login_painel(TestClient(painel.app))
    _post(c, "/agendar", data={"data": SABADO, "hora": "09:00", "servico": "Corte",
                             "barbeiro": "Rafael", "nome_cliente": "Ana",
                             "telefone": "(75) 99999-0000", "voltar_data": SABADO})
    assert agenda.agenda_do_dia(agenda.ler_data(SABADO))[0]["telefone"] == "5575999990000"


def test_card_da_agenda_tem_menu_de_mais_acoes():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel

    import painel
    agenda.agendar(TEL, "Ana", SABADO, "09:00", "Corte", "Rafael")
    html = _login_painel(TestClient(painel.app)).get(f"/?data={SABADO}").text
    assert 'class="mais-acoes"' in html and "Cancelar horário" in html


def test_faturamento_conta_so_o_que_aconteceu(monkeypatch):
    from datetime import datetime

    from fastapi.testclient import TestClient
    from test_bot import _login_painel

    import painel
    agenda.agendar("5575911110001", "Ana", SABADO, "09:00", "Corte", "Rafael")
    agenda.agendar("5575911110002", "Bia", SABADO, "10:00", "Corte + Barba", "Diego")
    agenda.agendar("5575911110003", "Caio", SABADO, "11:00", "Barba", "Rafael")
    falta = agenda.agendar("5575911110004", "Duda", SABADO, "13:00", "Corte", "Rafael")
    with db.conexao() as con:
        con.execute("UPDATE agendamentos SET status='falta' WHERE id=?", (falta["id"],))
    db.adicionar_despesa(SABADO, "Lâminas", 20)
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 21, 10, 30))
    ini, fim = agenda.ler_data("2026-11-01"), agenda.ler_data("2026-11-30")
    f = agenda.faturamento(ini, fim)
    assert f["realizado"] == 90 and f["qtd_realizado"] == 2      # 09:00 e 10:00
    assert f["previsto"] == 25 and f["faltas"] == 1 and f["perdido_faltas"] == 35
    assert list(f["por_barbeiro"]) == ["Diego", "Rafael"]
    html = _login_painel(TestClient(painel.app)).get("/faturamento?periodo=mes").text
    assert "R$ 90,00" in html and "R$ 70,00" in html and "Por barbeiro" in html


def _grade(alvo="", **dias):
    data = {"alvo": alvo}
    for wd in range(7):
        modo, ini, fim = dias.get(f"d{wd}", ("sem", "12:00", "13:00"))
        data.update({f"modo_{wd}": modo, f"ini_{wd}": ini, f"fim_{wd}": fim})
    return data


def test_almoco_em_grade_salao_e_barbeiro():
    from datetime import datetime

    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    c = _login_painel(TestClient(painel.app))
    sab = datetime.fromisoformat(SABADO).date()   # weekday 5
    qui = datetime.fromisoformat("2026-11-26").date()  # weekday 3
    # todo dia igual → vira modo fixo
    _post(c, "/bloqueios/almoco-grade", data=_grade(**{f"d{i}": ("com", "12:00", "13:00")
                                                     for i in range(7)}))
    assert db.almoco_salao()["modo"] == "fixo"
    # sábado sem pausa, quinta 11:30–12:30
    r = _post(c, "/bloqueios/almoco-grade", data=_grade(
        d1=("com", "12:00", "13:00"), d2=("com", "12:00", "13:00"),
        d3=("com", "11:30", "12:30"), d4=("com", "12:00", "13:00")), follow_redirects=False)
    assert "ok=" in r.headers["location"]
    assert agenda._intervalo_almoco(sab, None) is None
    assert agenda._intervalo_almoco(qui, None)[0].strftime("%H:%M") == "11:30"
    # Rafael: só sábado diferente, resto igual ao salão
    _post(c, "/bloqueios/almoco-grade", data=_grade(
        "Rafael", **{f"d{i}": ("herda", "", "") for i in range(7) if i != 5},
        d5=("com", "14:00", "14:30")))
    assert agenda._intervalo_almoco(sab, "Rafael")[0].strftime("%H:%M") == "14:00"
    assert agenda._intervalo_almoco(qui, "Rafael")[0].strftime("%H:%M") == "11:30"
    html = c.get("/bloqueios?almoco_de=Rafael").text
    assert "Igual ao salão" in html and 'value="Rafael" selected' in html


def test_almoco_em_grade_recusa_fim_antes_do_inicio():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    c = _login_painel(TestClient(painel.app))
    antes = db.almoco_salao()
    r = _post(c, "/bloqueios/almoco-grade", data=_grade(d2=("com", "13:00", "12:00")),
              follow_redirects=False)
    assert "erro=" in r.headers["location"] and db.almoco_salao() == antes


# ---------------- renomear / remover sem quebrar a agenda ----------------
def _form_equipe(c, renomear=None, folgas=None):
    from test_bot import _post
    data = {"nome": [], "nome_antigo": [], "especialidade": []}
    for i, (n, info) in enumerate(db.listar_barbeiros().items()):
        data["nome"].append((renomear or {}).get(n, n))
        data["nome_antigo"].append(n)
        data["especialidade"].append(info.get("especialidade") or "")
        data[f"folga_{i}"] = [str(x) for x in (folgas or {}).get(n, info.get("folgas") or [])]
    return _post(c, "/profissionais", data=data, follow_redirects=False)


def test_renomear_barbeiro_leva_os_horarios_e_nao_deixa_marcar_duplo():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel

    import painel
    db.salvar_almoco_barbeiro("Rafael", almoco={"inicio": "14:00", "fim": "15:00"})
    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    c = _login_painel(TestClient(painel.app))
    assert "ok=1" in _form_equipe(c, renomear={"Rafael": "Rafael Lima"}).headers["location"]
    assert "Rafael Lima" in db.listar_barbeiros()
    assert db.listar_barbeiros()["Rafael Lima"]["almoco"] == {"inicio": "14:00", "fim": "15:00"}
    assert agenda.agendamentos_futuros(TEL)[0]["barbeiro"] == "Rafael Lima"
    with pytest.raises(agenda.ErroAgenda):
        agenda.agendar("5575900000009", "Bia", SABADO, "10:00", "Corte", "Rafael Lima")


def test_nova_folga_avisa_quem_ja_estava_marcado():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel

    import painel
    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    c = _login_painel(TestClient(painel.app))
    loc = _form_equipe(c, folgas={"Rafael": [5]}).headers["location"]
    assert "erro=" in loc and "Ana" in __import__("urllib.parse").parse.unquote(loc)


def test_nao_remove_barbeiro_nem_servico_com_horario_marcado():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Barba", "Diego")
    c = _login_painel(TestClient(painel.app))
    r = _post(c, "/profissionais/remover", data={"nome": "Diego"}, follow_redirects=False)
    assert "erro=" in r.headers["location"] and "Diego" in db.listar_barbeiros()
    r = _post(c, "/servicos/remover", data={"nome": "Barba"}, follow_redirects=False)
    assert "erro=" in r.headers["location"] and "Barba" in db.listar_servicos()


def test_renomear_servico_leva_os_horarios():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Barba", "Diego")
    c = _login_painel(TestClient(painel.app))
    data = {"nome": [], "nome_antigo": [], "preco": [], "minutos": []}
    for n, (p, m) in db.listar_servicos().items():
        data["nome"].append("Barba completa" if n == "Barba" else n)
        data["nome_antigo"].append(n)
        data["preco"].append(str(p))
        data["minutos"].append(str(m))
    _post(c, "/servicos", data=data)
    ag = agenda.agendamentos_futuros(TEL)[0]
    assert ag["servico"] == "Barba completa"
    novo = agenda.remarcar(TEL, ag["id"], SABADO, "11:00")
    assert novo["ok"]


# ---------------- conversas completas no modo reserva ----------------
def _fala(at, tel, texto):
    return " ".join(at.responder(tel, texto))


def test_sem_ia_cancela_de_verdade():
    db.salvar_cliente(TEL, nome="Davi")
    agenda.agendar(TEL, "Davi", SABADO, "10:00", "Corte", "Rafael")
    at = Atendente(IAFora())
    r = _fala(at, TEL, "quero cancelar meu horário")
    assert "21/11" in r and "2026-11-21" not in r
    assert "Cancelado" in _fala(at, TEL, "sim")
    assert agenda.agendamentos_futuros(TEL) == []


def test_sem_ia_cancelar_com_dois_horarios_pergunta_qual():
    db.salvar_cliente(TEL, nome="Davi")
    agenda.agendar(TEL, "Davi", SABADO, "10:00", "Corte", "Rafael")
    agenda.agendar(TEL, "Davi", "2026-11-25", "15:00", "Barba", "Rafael")
    at = Atendente(IAFora())
    assert "1)" in _fala(at, TEL, "quero desmarcar")
    assert "Barba" in _fala(at, TEL, "o 2")
    _fala(at, TEL, "sim")
    assert [a["servico"] for a in agenda.agendamentos_futuros(TEL)] == ["Corte"]


def test_sem_ia_desistir_de_cancelar_mantem_horario():
    db.salvar_cliente(TEL, nome="Davi")
    agenda.agendar(TEL, "Davi", SABADO, "10:00", "Corte", "Rafael")
    at = Atendente(IAFora())
    _fala(at, TEL, "cancela")
    assert "continua" in _fala(at, TEL, "não")
    assert len(agenda.agendamentos_futuros(TEL)) == 1


def test_sem_ia_remarca_de_verdade():
    db.salvar_cliente(TEL, nome="Davi")
    agenda.agendar(TEL, "Davi", SABADO, "10:00", "Corte", "Rafael")
    at = Atendente(IAFora())
    assert "Pra qual dia" in _fala(at, TEL, "quero remarcar")
    assert "15:00" in _fala(at, TEL, "sexta")
    _fala(at, TEL, "15h")
    assert "trocado" in _fala(at, TEL, "sim")
    futuros = agenda.agendamentos_futuros(TEL)
    assert len(futuros) == 1 and futuros[0]["data"] == "2026-11-20" and futuros[0]["hora"] == "15:00"


def test_sem_ia_conversa_de_cliente_novo_ate_marcar():
    tel = "5575911119999"
    at = Atendente(IAFora())
    assert "R$ 35,00" in _fala(at, tel, "quanto é o corte?")
    assert "entendi" not in _fala(at, tel, "obrigado").lower()
    assert "não abre" in _fala(at, tel, "vocês abrem domingo?")
    assert "Abrimos sim" in _fala(at, tel, "abre sábado?")
    _fala(at, tel, "quero marcar")
    assert "dia" in _fala(at, tel, "corte")
    _fala(at, tel, "amanhã")
    assert "nome" in _fala(at, tel, "10h")
    assert "Fechado, Pedro" in _fala(at, tel, "Pedro")
    assert agenda.agendamentos_futuros(tel)[0]["hora"] == "10:00"
    assert db.obter_cliente(tel)["nome"] == "Pedro"


# ---------------- banco de respostas ----------------
def test_banco_de_respostas_tem_varias_versoes_e_nao_repete(monkeypatch):
    from barbearia import frases
    for chave, meta in frases.PADRAO.items():
        for v in meta["versoes"]:
            assert not frases.validar(chave, [v]), (chave, v)
            assert "me perde" not in v
    import random as _r
    monkeypatch.setattr(frases.random, "choice", _r.SystemRandom().choice)  # sorteio real
    vistas = [frases.f("agradecimento", telefone=TEL, s=", Ana") for _ in range(6)]
    assert all(a != b for a, b in zip(vistas, vistas[1:], strict=False))


def test_campo_desconhecido_e_chave_aberta_sao_recusados():
    from barbearia import frases
    assert frases.validar("marcado", ["Fechado {cliente}!"])
    assert frases.validar("marcado", ["Fechado {s!"])
    assert not frases.validar("marcado", ["Fechado{s}! {servico} {dia} às {hora}."])


def test_frase_sem_nome_fica_natural():
    from barbearia import frases
    txt = frases.f("marcado", s="", servico="Corte", dia="sábado (21/11)", hora="10:00",
                   barbeiro="Rafael")
    assert " ," not in txt and ",!" not in txt and txt[0].isupper() and "21/11" in txt


def test_dono_personaliza_respostas_no_painel_e_o_bot_usa():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    from barbearia import frases
    c = _login_painel(TestClient(painel.app))
    assert "Respostas prontas" in c.get("/respostas").text
    r = _post(c, "/respostas/salvar", data={"chave": "agradecimento",
              "textos": "Valeu{s}, tmj!\n\nDe nada{s}, volte sempre!"}, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    assert frases.versoes("agradecimento") == ["Valeu{s}, tmj!", "De nada{s}, volte sempre!"]
    assert _fala(Atendente(IAFora()), TEL, "obrigado") in ("Valeu, tmj!", "De nada, volte sempre!")
    r = _post(c, "/respostas/salvar", data={"chave": "agradecimento", "textos": "Oi {cliente}"},
              follow_redirects=False)
    assert "erro=" in r.headers["location"]
    assert frases.versoes("agradecimento")[0] == "Valeu{s}, tmj!"   # erro não apaga
    _post(c, "/respostas/restaurar", data={"chave": "agradecimento"})
    assert frases.versoes("agradecimento") == frases.PADRAO["agradecimento"]["versoes"]


def test_respostas_de_um_salao_nao_vazam_para_outro():
    from barbearia import contas, frases, tenancy
    frases.salvar("agradecimento", ["Só do salão 1"])
    sid2 = contas.criar_salao("outro", "Outro", "Rua X", "5575990009999")
    tok = tenancy.definir_salao(sid2)
    try:
        assert frases.versoes("agradecimento") == frases.PADRAO["agradecimento"]["versoes"]
    finally:
        tenancy.limpar_salao(tok)


# ---------------- cada personalidade fala do seu jeito ----------------
GIRIA = re.compile(r"\b(Bora|bora|Tamo junto|Fechou|fechou|Beleza|pra|pro|Opa|Eaí|cê|Show|tá|Tá)\b")


def _personalidade(p, **extra):
    from barbearia import autonomia
    autonomia.salvar_ia({"personalidade": p, **extra})


def test_versoes_de_todas_as_personalidades_sao_validas():
    from barbearia import frases, frases_estilos
    for estilo, banco in frases_estilos.ESTILOS.items():
        for chave, versoes in banco.items():
            assert chave in frases.PADRAO, (estilo, chave)
            assert not frases.validar(chave, versoes), (estilo, chave)


@pytest.mark.parametrize("pers", ["profissional", "vip"])
def test_personalidade_formal_nao_usa_giria_nem_emoji(pers):
    from barbearia import autonomia, frases
    _personalidade(pers)
    assert autonomia.ia()["usar_emoji"] is False
    campos = {**frases.EXEMPLO}
    for chave in frases.PADRAO:
        for _ in range(3):
            txt = frases.f(chave, telefone=TEL, **campos)
            assert not GIRIA.search(txt), (pers, chave, txt)
            assert txt == frases.tirar_emoji(txt), (pers, chave, txt)


def test_cada_personalidade_responde_diferente_sem_ia():
    respostas = {}
    for pers in ("parceiro", "descontraido", "profissional", "vip"):
        _personalidade(pers)
        respostas[pers] = _fala(Atendente(IAFora()), f"55759111{len(respostas):05d}", "oi")
    assert len(set(respostas.values())) == 4, respostas
    assert "😄" in respostas["descontraido"] or "✂️" in respostas["descontraido"]


def test_personalizado_respeitoso_vira_banco_formal():
    from barbearia import frases
    _personalidade("custom", tom="sério", formalidade="respeitoso", usar_emoji=False)
    assert frases.config_estilo()["estilo"] == "profissional"


def test_emoji_desligado_tambem_vale_para_a_ia():
    _personalidade("parceiro", usar_emoji=False)
    r = _fala(Atendente(FakeIA(["Fechado! 😎 Te espero ✂️"])), TEL, "valeu")
    assert "😎" not in r and "✂" not in r and "Fechado" in r


def test_filtro_de_robotismo_nao_poe_giria_no_vip():
    from barbearia import humanizar
    _personalidade("vip")
    assert humanizar.suavizar_tom("Perfeito! Seu horário está reservado.").startswith("Certo.")
    _personalidade("parceiro")
    assert humanizar.suavizar_tom("Perfeito! Seu horário está reservado.").startswith("Beleza.")


def test_prompt_da_ia_traz_frases_modelo_da_personalidade():
    from barbearia import persona
    _personalidade("vip")
    txt = persona.montar(None, None, True)
    assert "COMO ESTA CASA FALA" in txt and "Atendimento VIP" in txt
    bloco = txt.split("COMO ESTA CASA FALA")[1].split("\n\n")[0]
    assert "prazer" in bloco and "Bora" not in bloco


def test_textos_das_automacoes_seguem_a_personalidade():
    from barbearia import autonomia
    padrao = autonomia.lembrete()["modelo"]
    _personalidade("vip")
    txt = autonomia.montar_aviso(estilo="fixo", modelo=padrao, tarefa="", nome="Ana",
                                 servico="Corte", barbeiro="Rafael", hora="10:00",
                                 data="21/11", dia_semana="sábado")
    assert txt.startswith("Olá, Ana") and "Fala" not in txt
    # salvar sem mexer mantém o padrão (continua acompanhando a personalidade)
    vip = autonomia.modelo_efetivo(padrao)
    assert vip != padrao and autonomia.modelo_para_salvar(vip) == padrao
    # texto do dono fica do jeito dele
    assert autonomia.modelo_efetivo("Fala {nome}, meu texto") == "Fala {nome}, meu texto"


def test_resposta_que_o_dono_escreveu_nao_e_alterada():
    from barbearia import frases
    _personalidade("vip")
    frases.salvar("agradecimento", ["Valeu{s}, tmj! 🤙"])
    assert frases.f("agradecimento", s=", Ana") == "Valeu, Ana, tmj! 🤙"


# ---------------- cada salão é individual ----------------
def test_salao_novo_nao_usa_numero_do_dono_do_env(monkeypatch):
    from barbearia import contas, tenancy
    monkeypatch.setenv("TELEFONE_DONO", "5575999998888")
    assert db.telefone_dono_cadastrado() == "5575999998888"          # salão 1 usa o .env
    sid2 = contas.criar_salao("novo-env", "Novo", "Rua 2")
    tok = tenancy.definir_salao(sid2)
    try:
        assert db.telefone_dono_cadastrado() == ""                     # salão 2 não
        assert db.endereco() == "Rua 2"
        from barbearia.atendente import _eh_dono
        assert not _eh_dono("5575999998888")
    finally:
        tenancy.limpar_salao(tok)


def test_salao_sem_servicos_nao_oferece_horario_ficticio():
    from barbearia import contas, tenancy
    sid2 = contas.criar_salao("vazio", "Barbearia Vazia", "Rua 3", "5575911110000")
    tok = tenancy.definir_salao(sid2)
    try:
        ia = FakeIA(["Temos Rafael sábado às 10h!"])
        r = _fala(Atendente(ia), TEL, "quero marcar corte sábado")
        assert ia.chamadas == [] and "Rafael" not in r and "equipe" in r
        db.salvar_servicos({"Degradê": (40.0, 40)})
        db.salvar_barbeiros([{"nome": "Caio", "folgas": []}])
        assert contas.bot_pronto(sid2)
    finally:
        tenancy.limpar_salao(tok)


def test_mesmo_cliente_em_dois_saloes_nao_divide_limite(monkeypatch):
    from barbearia import atendente, contas, tenancy
    monkeypatch.setattr(atendente, "LIMITE_MENSAGENS", 2)
    sid2 = contas.criar_salao("lim2", "Dois", "Rua", "5575911110001")
    for _ in range(2):
        atendente._excedeu_limite(TEL, 1000.0)
    assert atendente._excedeu_limite(TEL, 1000.0)            # estourou no salão 1
    tok = tenancy.definir_salao(sid2)
    try:
        assert not atendente._excedeu_limite(TEL, 1000.0)    # no salão 2 está zerado
    finally:
        tenancy.limpar_salao(tok)


def test_limite_de_saloes(monkeypatch):
    from barbearia import contas
    monkeypatch.setenv("LIMITE_SALOES", "2")
    contas.criar_salao("s2", "S2")
    with pytest.raises(ValueError, match="Limite de 2"):
        contas.criar_salao("s3", "S3")


def test_cada_salao_tem_instancia_e_chave_proprias():
    from barbearia import contas
    a = contas.criar_salao("inst-a", "A")
    b = contas.criar_salao("inst-b", "B")
    assert len({contas.instance_evolution(x) for x in (1, a, b)}) == 3
    contas.salvar_gemini_api_key(a, "chave-do-salao-a-123")
    assert contas.gemini_api_key(a) == "chave-do-salao-a-123" and contas.gemini_api_key(b) == ""


# ---------------- personalidade criada pelo salão ----------------
def _criada(**extra):
    _personalidade("custom", tom="brincalhão, chama todo mundo de chefe", formalidade="leve",
                   usar_emoji=False, **extra)


def test_cumprimento_criado_pelo_salao_vale_sem_ia():
    _criada(apresentacao="Fala, chefe{s}! Aqui é o Zé da {salao}. Bora dar um tapa no visual?")
    r = _fala(Atendente(IAFora()), TEL, "oi")
    assert r.startswith("Fala, chefe") and "Bora dar um tapa" in r


def test_palavras_proibidas_nao_saem_nas_respostas_prontas():
    from barbearia import frases
    _criada(palavras_evitar="Bora, Tamo junto, Opa")
    for chave in frases.PADRAO:
        for _ in range(3):
            txt = frases.f(chave, telefone=TEL, **frases.EXEMPLO)
            assert not re.search(r"\b(Bora|bora|Tamo junto|Opa)\b", txt), (chave, txt)


def test_ia_recebe_a_personalidade_criada():
    from barbearia import persona
    _criada(apresentacao="Fala, chefe!", palavras_usar="chefe, na régua",
            palavras_evitar="mano", exemplos_frases="Sábado tá voando!\nTe espero às 15h.")
    txt = persona.montar(None, None, True)
    bloco = txt.split("PERSONALIDADE CRIADA PELO SALÃO")[1]
    for pedaco in ("Fala, chefe!", "na régua", "NUNCA use", "mano", "Sábado tá voando!"):
        assert pedaco in bloco
    _personalidade("vip")
    assert "PERSONALIDADE CRIADA PELO SALÃO" not in persona.montar(None, None, True)


def test_tela_automacoes_salva_o_criador_e_mostra_previas():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    from barbearia import autonomia
    c = _login_painel(TestClient(painel.app))
    html = c.get("/configuracoes").text
    assert html.count('class="pers-amostra"') == 5 and 'id="pers-criador"' in html
    base = {"ia_personalidade": "custom", "ia_tom": "do meu jeito", "ia_formalidade": "leve",
            "ia_tamanho": "curta", "ia_emoji": "0"}
    r = _post(c, "/configuracoes", data={**base, "ia_apresentacao": "Oi {cliente}"},
              follow_redirects=False)
    assert "erro=" in r.headers["location"]
    _post(c, "/configuracoes", data={**base, "ia_apresentacao": "Fala{s}! Aqui é da {salao}.",
                                     "ia_palavras_evitar": "mano", "ia_exemplos": "Fechou!"})
    cfg = autonomia.ia()
    assert cfg["personalidade"] == "custom" and cfg["apresentacao"] == "Fala{s}! Aqui é da {salao}."
    assert cfg["palavras_evitar"] == "mano" and cfg["exemplos_frases"] == "Fechou!"


# ---------------- logo e acesso do barbeiro ----------------
_PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
        b"\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00"
        b"\x00\x00IEND\xaeB`\x82")


def test_cada_salao_tem_a_propria_logo_no_topo():
    from fastapi.testclient import TestClient
    from test_bot import _login_painel, _post

    import painel
    from barbearia import contas
    c1 = _login_painel(TestClient(painel.app))
    r = _post(c1, "/salao", data={"nome": "Navalha", "endereco": "Rua 1", "telefone_dono": "75981829675"},
              files={"logo": ("logo.png", _PNG, "image/png")}, follow_redirects=False)
    assert r.status_code == 303
    home = c1.get("/").text
    assert 'class="brand-mark salao"' in home and ">Navalha<" in home
    assert c1.get("/logo-salao").content == _PNG
    # outro salão: sem logo, não enxerga a do salão 1
    sid2 = contas.criar_salao("dois-logo", "Salão Dois")
    contas.criar_dono("dono2", "abcd", sid2)
    c2 = TestClient(painel.app)
    c2.get("/login")
    _post(c2, "/login", data={"username": "dono2", "senha": "abcd", "next": "/"})
    assert c2.get("/logo-salao").status_code == 404
    assert 'class="brand-mark salao"' not in c2.get("/").text and ">Salão Dois<" in c2.get("/").text


def test_barbeiro_so_mexe_no_que_e_dele():
    from fastapi.testclient import TestClient
    from test_bot import _post

    import painel
    from barbearia import contas
    meu = agenda.agendar("5575911110001", "Ana", SABADO, "09:00", "Corte", "Rafael")
    outro = agenda.agendar("5575911110002", "Bia", SABADO, "09:00", "Barba", "Diego")
    contas.criar_barbeiro("rafa", "1234", 1, "Rafael")
    c = TestClient(painel.app)
    c.get("/login")
    assert _post(c, "/login", data={"username": "RAFA", "senha": "1234", "next": "/"},
                 follow_redirects=False).status_code == 303
    html = c.get(f"/?data={SABADO}").text
    assert "Rafael" in html and "Trocar dois" not in html
    for url in ("/servicos", "/estoque", "/faturamento", "/configuracoes", "/respostas",
                "/salao", "/whatsapp", "/profissionais", "/registro"):
        assert c.get(url, follow_redirects=False).status_code in (303, 403), url
    for acao in ("/cancelar", "/agenda/falta", "/agenda/confirmar", "/agenda/avisar-atraso"):
        r = _post(c, acao, data={"id": str(outro["id"]), "data": SABADO}, follow_redirects=False)
        assert r.status_code == 403, acao
    assert agenda.obter_agendamento(outro["id"])["status"] == "confirmado"
    # o dele pode
    _post(c, "/cancelar", data={"id": str(meu["id"]), "data": SABADO})
    assert agenda.obter_agendamento(meu["id"])["status"] == "cancelado"
    # marcar: sempre no nome dele, mesmo forçando outro barbeiro
    _post(c, "/agendar", data={"data": SABADO, "hora": "10:00", "servico": "Corte",
                               "barbeiro": "Diego", "nome_cliente": "Caio", "telefone": ""})
    novos = [i for i in agenda.agenda_do_dia(agenda.ler_data(SABADO)) if i["nome_cliente"] == "Caio"]
    assert novos and novos[0]["barbeiro"] == "Rafael"
    # horários livres que ele vê são os dele
    j = c.get("/api/horarios-livres", params={"data": SABADO, "servico": "Corte",
                                              "barbeiro": "Diego"}).json()
    assert "10:00" not in j["horarios"]
