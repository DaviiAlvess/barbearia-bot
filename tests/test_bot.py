"""Testes sem internet: a IA é simulada (FakeIA) e o relógio é fixo."""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from barbearia import agenda, atendente, db, ferramentas, humanizar, persona  # noqa: E402
from barbearia.atendente import Atendente  # noqa: E402

# Quinta-feira 19/11/2026 10:00
AGORA = datetime(2026, 11, 19, 10, 0)
SABADO = "2026-11-21"
SEGUNDA = "2026-11-23"
QUARTA = "2026-11-25"
TEL = "5575911112222"


@pytest.fixture(autouse=True)
def ambiente(tmp_path, monkeypatch):
    from barbearia import tenancy
    monkeypatch.setattr(db, "CAMINHO_BANCO", str(tmp_path / "t.db"))
    monkeypatch.setattr(agenda, "agora", lambda: AGORA)
    monkeypatch.delenv("TELEFONE_DONO", raising=False)
    monkeypatch.delenv("SALAO_ID", raising=False)
    monkeypatch.delenv("EVOLUTION_SALAO_ID", raising=False)
    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_SENHA", "admin123")
    atendente._recentes.clear()
    tenancy.definir_salao(1)
    db.criar_tabelas()
    # Testes de agenda antigos assumem almoço 12–13; no painel real sem cadastro = sem pausa.
    db.salvar_almoco_salao(modo="fixo", fixo={"inicio": "12:00", "fim": "13:00"})


class FakeIA:
    """Devolve respostas roteirizadas e guarda o que recebeu."""

    def __init__(self, roteiro):
        self.roteiro = list(roteiro)
        self.chamadas = []

    def gerar(self, instrucoes, historico, ferramentas_):
        self.chamadas.append((instrucoes, [dict(h) for h in historico]))
        item = self.roteiro.pop(0)
        if isinstance(item, str):
            return {"role": "model", "parts": [{"text": item}]}
        return {"role": "model", "parts": [{"functionCall": {"name": item[0], "args": item[1]}}]}


# ---------------- agenda ----------------
def test_dia_fechado():
    r = agenda.horarios_livres(SEGUNDA, "corte")
    assert r["fechado"] is True


def test_almoco_e_folga():
    r = agenda.horarios_livres(SABADO, "Corte")
    livres = r["livres_por_barbeiro"]
    assert "Thiago" not in livres  # folga sábado
    assert "12:00" not in livres["Rafael"] and "12:30" not in livres["Rafael"]
    assert livres["Rafael"][0] == "08:00" and livres["Rafael"][-1] == "16:30"


def test_sem_almoco_lista_do_abre_ao_fecha():
    """Sem almoço cadastrado → vagos contínuos dentro do expediente."""
    db.salvar_almoco_salao(modo="fixo", fixo=None, por_dia={})
    r = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    livres = r["livres_por_barbeiro"]["Rafael"]
    assert "12:00" in livres and "12:30" in livres
    assert livres[0] == "08:00" and livres[-1] == "16:30"
    assert agenda._intervalo_almoco(
        datetime.fromisoformat(SABADO).date(), "Rafael",
    ) is None


def test_dia_todo_vago_pede_horario_do_cliente():
    r = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    assert r["dia_todo_vago"] is True and r["total_ocupados"] == 0
    assert r["total_livres"] > 1
    assert r["faixa_livre"]["inicio"] == "08:00"
    assert "todo livre" in r["mensagem"].lower() or "dia todo" in r["mensagem"].lower()
    assert "pergunte" in r["mensagem"].lower()
    # agora o bot mostra TODOS os horários livres (lista pronta) e pergunta qual prefere
    assert "mostre todos" in (r.get("como_falar") or "").lower()
    assert r["lista_pronta_por_barbeiro"]["Rafael"].startswith("Manhã: 08:00")

    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    r2 = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    assert r2["dia_todo_vago"] is False and r2["total_ocupados"] >= 1
    assert "MOSTRE TODOS" in r2["mensagem"] and "OCUPADOS" in r2["mensagem"]


def test_dia_todo_vago_falso_com_reserva_temp():
    """Pré-reserva ativa ocupa faixa: não pode dizer 'dia todo livre'."""
    db.reservar_horario_temp(
        "5575111111111", "Rafael", f"{SABADO} 14:00", f"{SABADO} 14:30", ttl_seg=120,
    )
    r = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    assert r["dia_todo_vago"] is False
    assert "14:00" not in r["livres_por_barbeiro"]["Rafael"]
    db.liberar_reservas_telefone("5575111111111")


def test_hoje_nao_oferece_horario_passado():
    r = agenda.horarios_livres("2026-11-19", "Corte", "Rafael")
    assert r["livres_por_barbeiro"]["Rafael"][0] == "10:30"
    assert r.get("agora") == "10:00"
    assert r.get("nao_oferecer_antes") == "10:15"


def test_hoje_11h05_nao_oferece_11h00(monkeypatch):
    """Bug real: às 11:05 a IA oferecia 11:00 — slot já passou."""
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 19, 11, 5))
    r = agenda.horarios_livres("2026-11-19", "Corte", "Rafael")
    livres = r["livres_por_barbeiro"]["Rafael"]
    assert "11:00" not in livres
    assert livres[0] >= "11:30"
    assert r.get("agora") == "11:05"
    assert "AGORA são 11:05" in (r.get("mensagem") or "")
    assert "livres_por_barbeiro" in (r.get("mensagem") or "")


def test_interpretar_hora_padrao_24h():
    assert agenda.interpretar_hora("1h")["hora"] == "13:00"
    assert agenda.interpretar_hora("às 2")["hora"] == "14:00"
    assert agenda.interpretar_hora("1 da tarde")["hora"] == "13:00"
    assert agenda.interpretar_hora("2 da tarde")["hora"] == "14:00"
    assert agenda.interpretar_hora("15h")["hora"] == "15:00"
    assert agenda.interpretar_hora("10h")["hora"] == "10:00"
    assert agenda.interpretar_hora("9 da noite")["hora"] == "21:00"
    assert agenda.interpretar_hora("meio-dia")["hora"] == "12:00"
    # Fala solta na marcação → grava/responde 13:00
    ag = agenda.agendar(TEL, "João", SABADO, "1h", "Corte", "Rafael")
    assert ag["hora"] == "13:00"


def test_resolver_hora_ferramenta():
    from barbearia import ferramentas
    r = ferramentas.executar("resolver_hora", {"quando": "1 da tarde"}, TEL)
    assert r["hora"] == "13:00"
    assert "13:00" in r["como_falar"]


def test_servico_longo_respeita_almoco_e_conflito():
    agenda.agendar(TEL, "Ana", SABADO, "09:00", "Corte", "Rafael")
    r = agenda.horarios_livres(SABADO, "Corte + Barba", "Rafael")["livres_por_barbeiro"]["Rafael"]
    assert "09:00" not in r and "08:30" not in r  # 60 min bateria no 09:00
    assert "11:30" not in r                         # bateria no almoço
    assert "10:00" in r and "11:00" in r


def test_dono_checa_horario_e_agenda_para_cliente(monkeypatch):
    """Dono cadastrado: se a hora pedida ocupou, sugere próximos; se aprovar, marca."""
    monkeypatch.setenv("TELEFONE_DONO", "dono")
    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    chk = agenda.checar_horario_pedido(SABADO, "10:00", "Corte", "Rafael")
    assert chk["livre"] is False
    info = chk["por_barbeiro"]["Rafael"]
    assert info["ocupado_com"]["nome_cliente"] == "Ana"
    assert info["mais_proximo"] in info["livres_ate_fechar"]
    assert "10:00" not in info["livres_ate_fechar"]
    assert "10:30" in info["livres_ate_fechar"]

    livre = agenda.checar_horario_pedido(SABADO, "11:00", "Corte", "Rafael")
    assert livre["livre"] is True

    r = ferramentas.executar(
        "agendar_para_cliente",
        {"nome_cliente": "João", "data": SABADO, "hora": "11:00",
         "servico": "Corte", "barbeiro": "Rafael"},
        "dono",
    )
    assert r.get("ok") and r["nome_cliente"] == "João"
    # cliente comum não usa agendar_para_cliente
    neg = ferramentas.executar(
        "agendar_para_cliente",
        {"nome_cliente": "X", "data": SABADO, "hora": "14:00", "servico": "Corte"},
        TEL,
    )
    assert "erro" in neg

    txt = persona.montar(None, None, True, modo_dono=True)
    assert "MODO DONO" in txt and "checar_horario" in txt
    assert "quem_no_horario" in txt

    quem = agenda.quem_no_horario(SABADO, "10:00", "Rafael")
    assert quem["total"] == 1
    assert quem["por_barbeiro"]["Rafael"][0]["nome_cliente"] == "Ana"
    assert ferramentas.executar(
        "quem_no_horario", {"data": SABADO, "hora": "10:00", "barbeiro": "Rafael"}, "dono",
    )["total"] == 1


def test_horarios_livres_desconta_ocupados_e_duraçao():
    """'Todos os vagos' = agenda real: preenchidos fora, só o que a duração cabe."""
    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte + Barba", "Rafael")  # 10:00–11:00
    corte = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    longo = agenda.horarios_livres(SABADO, "Corte + Barba", "Rafael")
    # Ocupado aparece no detalhe
    assert corte["ocupados_por_barbeiro"]["Rafael"][0]["inicio"] == "10:00"
    assert corte["ocupados_por_barbeiro"]["Rafael"][0]["fim"] == "11:00"
    # Corte 30 min: 10:00 e 10:30 ocupados; 09:30 livre (termina 10:00)
    lc = corte["livres_por_barbeiro"]["Rafael"]
    assert "10:00" not in lc and "10:30" not in lc
    assert "09:30" in lc and "11:00" in lc
    # Corte+Barba 60 min: 09:30 também some (iria até 10:30, bate no 10:00)
    ll = longo["livres_por_barbeiro"]["Rafael"]
    assert "09:30" not in ll and "10:00" not in ll and "10:30" not in ll
    assert "09:00" in ll and "11:00" in ll
    assert longo["duracao_min"] == 60 and "cabe inteiro" in longo["regra"]


def test_nao_deixa_marcar_duas_vezes():
    agenda.agendar(TEL, "A", SABADO, "10:00", "Corte", "Diego")
    with pytest.raises(agenda.ErroAgenda):
        agenda.agendar("outro", "B", SABADO, "10:00", "Barba", "Diego")


def test_sem_barbeiro_pega_quem_esta_livre():
    a = agenda.agendar(TEL, "A", SABADO, "10:00", "Corte")
    b = agenda.agendar("2", "B", SABADO, "10:00", "Corte")
    assert a["barbeiro"] != b["barbeiro"]


def test_nomes_de_servico():
    assert agenda.achar_servico("corte e barba") == "Corte + Barba"
    assert agenda.achar_servico("quero corte e barba") == "Corte + Barba"
    assert agenda.achar_servico("platinado") == "Luzes / Platinado"
    assert agenda.achar_servico("CORTE") == "Corte"
    assert agenda.achar_barbeiro("rafael") == "Rafael"


def test_interpretar_data_nao_alucina_dia_semana():
    """21/11/2026 é sábado — nunca sexta. Ferramenta e calendário batem."""
    r = agenda.interpretar_data("2026-11-21")
    assert r["dia_semana"] == "sábado" and r["data"] == "2026-11-21"
    assert "sábado" in r["texto"] and "sexta" not in r["texto"]
    # AGORA do teste é quinta 19/11 → próximo sábado = 21/11
    r2 = agenda.interpretar_data("sábado")
    assert r2["data"] == "2026-11-21" and r2["dia_semana"] == "sábado"
    r3 = agenda.interpretar_data("21/11")
    assert r3["data"] == "2026-11-21" and r3["dia_semana"] == "sábado"
    r4 = agenda.interpretar_data("amanhã")
    assert r4["data"] == "2026-11-20" and r4["dia_semana"] == "sexta"
    assert ferramentas.executar("resolver_data", {"quando": "21/11"}, TEL)["dia_semana"] == "sábado"
    cal = persona._calendario()
    assert "sábado = 2026-11-21" in cal
    assert "sexta = 2026-11-20" in cal


def test_remarcar_e_lista_de_espera():
    from barbearia import autonomia

    # sábado do Diego lotado por um cliente; outro entra na espera
    autonomia.salvar_fila({"avisar_espera": True})
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    ferramentas.executar("entrar_lista_espera", {"data": SABADO, "servico": "Corte", "barbeiro": "Diego"}, "espera")
    enviados = []
    r = ferramentas.executar("remarcar_agendamento",
                             {"id": ag["id"], "nova_data": QUARTA, "nova_hora": "15:00", "barbeiro": "Rafael"},
                             TEL, lambda t, m: enviados.append((t, m)))
    assert r["ok"] and r["novo"]["barbeiro"] == "Rafael"
    assert len(agenda.agendamentos_futuros(TEL)) == 1
    assert enviados and enviados[0][0] == "espera" and "Abriu vaga" in enviados[0][1]
    # não avisa duas vezes
    assert agenda.quem_esperava(SABADO, "Diego") == []


def test_cancelar_so_o_proprio():
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    assert "erro" in ferramentas.executar("cancelar_agendamento", {"id": ag["id"]}, "intruso")
    assert ferramentas.executar("cancelar_agendamento", {"id": ag["id"]}, TEL)["ok"]


def test_historico_recente_atendido_falta_cancelou(monkeypatch):
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 19, 8, 0))
    feito = agenda.agendar(TEL, "Ana", "2026-11-19", "09:00", "Corte", "Rafael")
    falta = agenda.agendar("5575999990000", "Beto", "2026-11-19", "10:00", "Corte", "Rafael")
    cancel = agenda.agendar("5575888880000", "Cia", SABADO, "11:00", "Corte", "Diego")
    futuro = agenda.agendar("5575777770000", "Futuro", SABADO, "14:00", "Corte", "Diego")
    agenda.marcar_falta(falta["id"])
    agenda.cancelar("5575888880000", cancel["id"])
    # depois das 10:30 do dia 19: o das 09:00 já é atendido; sábado ainda futuro
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 19, 12, 0))
    hist = agenda.historico_recente(45)
    rotulos = {i["id"]: i["rotulo"] for i in hist}
    assert rotulos[feito["id"]] == "Falta confirmar"  # ninguém confirmou ainda
    agenda.marcar_presenca(feito["id"], "veio")
    rotulos = {i["id"]: i["rotulo"] for i in agenda.historico_recente(45)}
    assert rotulos[feito["id"]] == "Atendido"
    assert rotulos[falta["id"]] == "Faltou"
    assert rotulos[cancel["id"]] == "Cancelou"
    assert futuro["id"] not in rotulos


def test_fidelidade(monkeypatch):
    for i in range(3):
        agenda.agendar(TEL, "Ana", SABADO, f"0{8 + i}:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 22, 9, 0))
    f = agenda.fidelidade(TEL)
    assert f["atendimentos_feitos"] == 3 and f["faltam_para_brinde"] == 7


def test_lembretes(monkeypatch):
    from barbearia import autonomia

    autonomia.salvar_lembrete({"modo": "automatico"})
    agenda.agendar(TEL, "Carlos Souza", "2026-11-20", "15:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 19, 18, 30))
    bot = Atendente(FakeIA([]))
    msgs = bot.mensagens_programadas()
    assert len(msgs) == 1 and "Carlos" in msgs[0][1] and "15:00" in msgs[0][1]
    assert bot.mensagens_programadas() == []  # não repete
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 20, 13, 30))
    msgs = bot.mensagens_programadas()
    assert len(msgs) == 1 and config.ENDERECO in msgs[0][1]  # lembrete de 2h antes, com endereço


# ---------------- conversa ----------------
def test_conversa_com_ferramentas_e_memoria():
    ia = FakeIA([
        ("ver_horarios_livres", {"data": SABADO, "servico": "Corte", "barbeiro": "Rafael"}),
        "Sábado com o Rafael tenho 08:00, 08:30 e 09:00.\n\nQual fica melhor pra você?",
        ("agendar", {"nome_cliente": "Marcos", "data": SABADO, "hora": "09:00",
                     "servico": "Corte", "barbeiro": "Rafael"}),
        "Fechado, Marcos! Sábado 21/11 às 09:00 com o Rafael. R$ 35,00.",
    ])
    bot = Atendente(ia)
    b1 = bot.responder(TEL, "fala, tem horário sábado com o rafael?")
    assert b1 == ["Sábado com o Rafael tenho 08:00, 08:30 e 09:00.", "Qual fica melhor pra você?"]
    # a IA recebeu o resultado da ferramenta com os horários reais
    hist = ia.chamadas[1][1]
    resp = hist[-1]["parts"][0]["functionResponse"]["response"]
    assert "08:00" in resp["livres_por_barbeiro"]["Rafael"]
    assert "início da conversa" in ia.chamadas[0][0]

    b2 = bot.responder(TEL, "9h, meu nome é Marcos")
    assert "Fechado" in b2[0]
    assert agenda.agendamentos_futuros(TEL)[0]["hora"] == "09:00"
    assert db.obter_cliente(TEL)["nome"] == "Marcos"
    assert "NÃO cumprimente" in ia.chamadas[2][0]  # não repete o "oi"


def test_cliente_que_volta_e_reconhecido():
    db.salvar_cliente(TEL, nome="Marcos", barbeiro_preferido="Diego", observacoes="degradê na 1")
    txt = persona.montar(db.obter_cliente(TEL), None, True)
    assert "Marcos" in txt and "Diego" in txt and "degradê na 1" in txt
    assert "2026-11-21" in txt and "sábado = 2026-11-21" in txt


def test_primeiro_contato_pede_e_salva_nome():
    """Cliente novo: persona manda perguntar o nome; ao dizer, lembrar_cliente grava e passa a chamar."""
    txt = persona.montar(None, None, True)
    assert "pergunte o nome" in txt.lower() or "Qual é o seu nome" in txt
    assert "tabela de preços" in txt.lower() or "serviços e a tabela" in txt.lower()
    assert "marcação" in txt.lower() or "marcar" in txt.lower()
    ia = FakeIA([
        ("lembrar_cliente", {"nome": "Marcos"}),
        "Beleza, Marcos! Quer que eu te mande os serviços e a tabela de preços, "
        "ou você já conhece e prefere seguir com a marcação?",
    ])
    bot = Atendente(ia)
    r = bot.responder(TEL, "meu nome é Marcos")
    assert db.obter_cliente(TEL)["nome"] == "Marcos"
    assert "Marcos" in r[0]
    # próxima conversa já reconhece
    ia2 = FakeIA(["Oi Marcos, tudo bem? Quer marcar de novo?"])
    assert "Marcos" in Atendente(ia2).responder(TEL, "oi")[0]
    assert 'Cliente conhecido: "Marcos"' in ia2.chamadas[0][0]


def test_passa_para_humano_e_avisa_dono(monkeypatch):
    monkeypatch.setenv("TELEFONE_DONO", "dono")
    enviados = []
    ia = FakeIA([("chamar_atendente_humano", {"motivo": "reclamação"}),
                 "Poxa, sinto muito. Já chamei o pessoal aqui, um minutinho."])
    bot = Atendente(ia, enviar=lambda t, m: enviados.append((t, m)))
    assert bot.responder(TEL, "o corte ficou horrível")
    assert enviados[0][0] == "dono"
    assert bot.responder(TEL, "alô?") == []  # bot fica quieto enquanto o humano atende
    assert "Bot religado" in bot.responder("dono", f"#bot {TEL}")[0]


def test_comandos_do_dono(monkeypatch):
    monkeypatch.setenv("TELEFONE_DONO", "dono")
    agenda.agendar(TEL, "Marcos", SABADO, "09:00", "Corte", "Rafael")
    bot = Atendente(FakeIA([]))
    r = bot.responder("dono", f"#agenda {SABADO}")[0]
    assert "Marcos" in r and "R$ 35,00" in r
    # nome do dia (sábado = 21/11/2026 no relógio fixo)
    r2 = bot.responder("dono", "#agenda sábado")[0]
    assert "Marcos" in r2 and "21/11" in r2
    # resumo da semana
    r3 = bot.responder("dono", "#agenda semana")[0]
    assert "21/11" in r3 and "1 ·" in r3
    # sem argumento: hoje + dica dos outros dias
    r4 = bot.responder("dono", "#agenda")[0]
    assert "21/11" in r4 and ("Outros dias" in r4 or "semana" in r4)
    assert "Comandos" in bot.responder("dono", "#ajuda")[0]


def test_eh_dono_aceita_com_ou_sem_55(monkeypatch):
    from barbearia import atendente as at
    from barbearia.atendente import _eh_dono
    monkeypatch.setenv("TELEFONE_DONO", "5575999990000")
    monkeypatch.setattr(at, "telefone_dono", lambda: "5575999990000")
    assert _eh_dono("5575999990000")
    assert _eh_dono("75999990000")
    assert not _eh_dono("5575888880000")


def test_telefone_dono_sempre_o_cadastrado(monkeypatch):
    """Dono = número cadastrado (painel/.env); QR conectado não manda."""
    from barbearia import atendente as at
    from barbearia import evolution as evo

    monkeypatch.setenv("TELEFONE_DONO", "5575981829675")
    monkeypatch.setattr(evo, "numero_conectado", lambda: "5575999990000")
    assert at.telefone_dono() == "5575981829675"
    db.salvar_telefone_dono("5575988880000")
    assert at.telefone_dono() == "5575988880000"


def test_normalizar_telefone_br_completa_55_ddd_e_nove(monkeypatch):
    """Sem 55, sem 9, ou só local — completa sem quebrar."""
    from barbearia import evolution as evo

    # Caso do perfil: 55+75+8 dígitos (faltou o 9)
    assert db.normalizar_telefone_br("557581829675") == "5575981829675"
    # Sem 55
    assert db.normalizar_telefone_br("75981829675") == "5575981829675"
    # Sem 55 e sem 9
    assert db.normalizar_telefone_br("7581829675") == "5575981829675"
    # Só local — usa DDD do WhatsApp conectado
    monkeypatch.setattr(evo, "numero_conectado", lambda *a, **k: "5575999990000")
    assert db.normalizar_telefone_br("981829675") == "5575981829675"
    assert db.normalizar_telefone_br("81829675") == "5575981829675"
    # Grava no cadastro já normalizado
    assert db.salvar_telefone_dono("7581829675") == "5575981829675"
    assert db.telefone_dono_cadastrado() == "5575981829675"


def test_api_whatsapp_numero_preenche_dono(monkeypatch):
    from fastapi.testclient import TestClient

    import painel as painel_mod
    from barbearia import evolution as evo

    monkeypatch.setattr(evo, "numero_conectado", lambda *a, **k: "557581829675")
    c = TestClient(painel_mod.app)
    _login_painel(c)
    r = c.get("/api/whatsapp/numero")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["numero"] == "5575981829675"
    html = c.get("/salao").text
    assert "Usar WhatsApp conectado" in html


def test_sem_bot_casa_mesmo_com_digito_a_mais():
    """Evelyn na lista sem 55 / com dígito extra ainda bloqueia o JID real."""
    db.adicionar_sem_bot("75991075838", "Evelyn")
    assert db.eh_sem_bot("557591075838")  # últimos 8 iguais: 91075838
    assert db.eh_sem_bot("7591075838")
    db.remover_sem_bot("557591075838")
    assert not db.eh_sem_bot("557591075838")


def test_sem_chat_bot_nao_responde(monkeypatch):
    """Número particular: bot fica quieto; dá para tirar da lista e voltar."""
    monkeypatch.setenv("TELEFONE_DONO", "dono")
    bot = Atendente(FakeIA(["Oi! Qual é o seu nome?", "E aí de novo!"]))
    assert bot.responder(TEL, "oi")  # ainda atende
    assert "Sem chat" in bot.responder("dono", f"#semchat {TEL} Maria")[0]
    assert db.eh_sem_bot(TEL)
    assert bot.responder(TEL, "oi sumiu?") == []  # quieto
    assert "religado" in bot.responder("dono", f"#comchat {TEL}")[0].lower()
    assert not db.eh_sem_bot(TEL)
    assert "de novo" in bot.responder(TEL, "oi de novo")[0]


def test_ia_fora_do_ar_responde_humano():
    class Quebrada:
        def gerar(self, *a):
            from barbearia.ia import ErroIA
            raise ErroIA("503")
    bot = Atendente(Quebrada())
    r = bot.responder(TEL, "oi")[0]
    assert "sistema" not in r.lower() and "internet" not in r.lower() and "trav" not in r.lower()
    # saudação: resposta pronta humanizada (não genérica seca)
    assert "leo" in r.lower() or "léo" in r.lower() or "marcar" in r.lower() or "preço" in r.lower() or "preco" in r.lower()
    hist, _, _ = db.carregar_conversa(TEL)
    assert hist and hist[-1]["role"] == "model"


def test_fallback_pronto_por_situacao():
    """Sem Gemini: preço manda tabela; endereço manda local; marcar pede o que falta."""
    from barbearia import respostas_prontas
    from barbearia.contexto_conversa import preparar_turno

    class Quebrada:
        def gerar(self, *a):
            from barbearia.ia import ErroIA
            raise ErroIA("503")

    bot = Atendente(Quebrada())
    preco = "\n".join(bot.responder(TEL, "manda a tabela de preços"))
    assert "R$" in preco and "Corte" in preco
    assert "sistema" not in preco.lower()

    db.salvar_conversa(TEL, [], 0)
    end = "\n".join(bot.responder(TEL, "qual o endereço?"))
    assert db.endereco().split(",")[0] in end or "Rua" in end or "fica" in end.lower()

    pac = preparar_turno("quero corte sábado", hist=[], cliente={})
    txt = respostas_prontas.montar("quero corte sábado", pacote=pac)
    assert "Corte" in txt or "corte" in txt.lower()
    assert "sábado" in txt.lower() or "sabado" in txt.lower() or "dia" in txt.lower()
    assert humanizar.em_baloes(txt)


def test_garantir_conexao_nao_religar_em_connecting(monkeypatch):
    """Em connecting com QR fresco — não reinicia (evita invalidar o código)."""
    from barbearia import evolution as evo
    from barbearia import operacao

    evo._qr_cache.clear()
    evo._connecting_desde.clear()
    evo._cache_qr_set("barbearia", "data:image/png;base64,QQ==")
    evo.marcar_connecting("barbearia")
    reset = {"n": 0}
    monkeypatch.setattr(operacao.evo, "estado_conexao", lambda instance: "connecting")
    monkeypatch.setattr(operacao.evo, "conectar", lambda instance=None: (_ for _ in ()).throw(AssertionError("não connect")))
    monkeypatch.setattr(operacao.evo, "reiniciar_qr", lambda instance=None: reset.__setitem__("n", reset["n"] + 1))
    monkeypatch.setattr(operacao.evo, "connecting_travado", lambda instance=None, **k: False)
    assert operacao.garantir_conexao("barbearia") == "connecting"
    assert reset["n"] == 0


def test_garantir_conexao_nunca_faz_logout_nem_apaga_sozinho(monkeypatch):
    """Connecting eterno NÃO apaga a sessão: no máximo um restart do socket (sem logout)."""
    from barbearia import evolution as evo
    from barbearia import operacao

    evo._qr_cache.clear()
    evo._connecting_desde.clear()
    operacao._religar.clear()
    chamadas = {"qr": 0, "logout": 0, "delete": 0, "restart": 0}
    monkeypatch.setattr(operacao.evo, "estado_conexao", lambda instance: "connecting")
    monkeypatch.setattr(operacao.evo, "numero_conectado", lambda instance=None: "5575999990000")  # já pareada
    monkeypatch.setattr(operacao.evo, "connecting_travado", lambda instance=None, **k: True)
    monkeypatch.setattr(operacao.evo, "reiniciar_qr", lambda instance=None: chamadas.__setitem__("qr", 1))
    monkeypatch.setattr(operacao.evo, "logout", lambda instance=None: chamadas.__setitem__("logout", 1))
    monkeypatch.setattr(operacao.evo, "apagar_instancia", lambda instance=None: chamadas.__setitem__("delete", 1))
    monkeypatch.setattr(
        operacao.evo, "reiniciar_conexao",
        lambda instance=None: chamadas.__setitem__("restart", chamadas["restart"] + 1) or True,
    )
    monkeypatch.setattr(operacao.time, "sleep", lambda s: None)
    assert operacao.garantir_conexao("barbearia") == "connecting"
    assert operacao.garantir_conexao("barbearia") == "connecting"  # 2º tick: ainda dentro da espera
    assert chamadas["restart"] == 1  # um só restart, depois espera crescente
    assert chamadas["qr"] == chamadas["logout"] == chamadas["delete"] == 0


def test_garantir_conexao_close_pareado_espera_antes_de_religar(monkeypatch):
    from barbearia import operacao

    operacao._religar.clear()
    restarts = []
    monkeypatch.setattr(operacao.evo, "estado_conexao", lambda instance: "close")
    monkeypatch.setattr(operacao.evo, "numero_conectado", lambda instance=None: "5575999990000")
    monkeypatch.setattr(operacao.evo, "reiniciar_conexao", lambda instance=None: restarts.append(1) or True)
    monkeypatch.setattr(operacao.evo, "conectar",
                        lambda instance=None: (_ for _ in ()).throw(AssertionError("não connect")))
    monkeypatch.setattr(operacao.time, "sleep", lambda s: None)
    for _ in range(5):
        operacao.garantir_conexao("barbearia")
    assert len(restarts) == 1
    operacao._religar["barbearia"]["prox"] = 0  # passou a espera
    operacao.garantir_conexao("barbearia")
    assert len(restarts) == 2


def test_webhook_connection_update_close_nao_religa_na_hora(monkeypatch):
    """Queda avisada pelo webhook: só registra (quando e por quê). Quem religar é o watchdog, com espera."""
    import bot_whatsapp
    from barbearia import evolution as evo

    drenado = []
    monkeypatch.setattr(evo, "garantir_webhook", lambda instance=None, **k: True)
    monkeypatch.setattr(evo, "limpar_connecting", lambda instance=None: None)
    monkeypatch.setattr(
        bot_whatsapp.operacao, "drenar_fila",
        lambda sid, instance: drenado.append((sid, instance)) or 0,
    )
    monkeypatch.setattr(
        bot_whatsapp.operacao, "sincronizar_wa_conectado",
        lambda instance, salao_id=None: {"trocou": False, "descartados": 0, "wa": ""},
    )
    monkeypatch.setattr(
        bot_whatsapp.operacao, "ciclo_salao",
        lambda salao: (_ for _ in ()).throw(AssertionError("open não chama ciclo_salao")),
    )
    monkeypatch.setattr(bot_whatsapp.contas, "salao_da_instance", lambda inst: 1)
    bot_whatsapp.tratar_mensagem({"event": "connection.update", "instance": "barbearia",
                                  "data": {"instance": "barbearia", "state": "close", "statusReason": 440}})
    assert drenado == []
    ev = db.ultimos_wa_eventos(3)
    assert ev and ev[0]["estado"] == "close" and "conflito" in ev[0]["motivo"]
    assert db.wa_fora_desde() is not None
    # voltou: aí sim drena a fila (sem connect/ciclo agressivo)
    bot_whatsapp.tratar_mensagem({"event": "connection.update", "instance": "barbearia",
                                  "data": {"instance": "barbearia", "state": "open", "statusReason": 200}})
    assert drenado and drenado[0][0] == 1
    assert db.wa_fora_desde() is None


def test_painel_whatsapp_pareado_reconectando_nao_oferece_qr_destrutivo(monkeypatch):
    from fastapi.testclient import TestClient

    import painel
    monkeypatch.setattr(painel.evo, "estado_conexao", lambda instance=None: "close")
    monkeypatch.setattr(painel.evo, "numero_conectado", lambda instance=None: "5575999990000")
    monkeypatch.setattr(painel.evo, "conectar",
                        lambda instance=None: (_ for _ in ()).throw(AssertionError("painel não faz connect")))
    cli = _login_painel(TestClient(painel.app))
    html = cli.get("/whatsapp").text
    assert "Reconectando" in html and "Não precisa fazer" in html
    assert "Tentar religar agora" in html
    assert "confirm(" in html  # QR novo só com confirmação, escondido
    r = _post(cli, "/whatsapp/reconectar", follow_redirects=False)
    assert r.status_code == 303


def test_aviso_na_agenda_se_whatsapp_fora_mais_de_5_min(monkeypatch):
    import time as _t

    from fastapi.testclient import TestClient

    import painel
    db.registrar_wa_evento(1, "open", "webhook")
    db.registrar_wa_evento(1, "close", "WhatsApp aberto em outro lugar (conflito)")
    cli = _login_painel(TestClient(painel.app))
    assert "WhatsApp fora do ar" not in cli.get("/").text  # acabou de cair
    monkeypatch.setattr(db, "wa_fora_desde", lambda: _t.time() - 600)
    assert "WhatsApp fora do ar" in cli.get("/").text


def test_fila_envio_outbox_nao_duplica_e_marca_ok(monkeypatch):
    """Mensagem que falhou vai pra fila; reenvio marca enviado; igual não duplica."""
    import time as _time

    from barbearia import operacao
    from barbearia.evolution import ErroEnvio

    eid = db.enfileirar_envio(TEL, "Oi Guilherme, seguindo a marcação.", instance="barbearia", erro="closed")
    assert eid > 0
    eid2 = db.enfileirar_envio(TEL, "Oi Guilherme, seguindo a marcação.", instance="barbearia", erro="closed")
    assert eid2 == eid
    assert db.contar_fila_envio() == 1

    # força pronto pra agora
    with db.conexao() as con:
        con.execute("UPDATE fila_envio SET proximo_em = 0 WHERE id = ?", (eid,))

    def fake_enviar(numero, texto, instance=None):
        assert numero == TEL
        assert "Guilherme" in texto

    monkeypatch.setattr(operacao.evo, "enviar_texto", fake_enviar)
    monkeypatch.setattr(operacao, "garantir_conexao", lambda instance: "open")
    n = operacao.drenar_fila(1, "barbearia")
    assert n == 1
    assert db.contar_fila_envio() == 0

    # falha de conexão → adia sem queimar tentativa (flap)
    db.enfileirar_envio(TEL, "segunda tentativa", instance="barbearia", erro="x", delay_seg=0)
    with db.conexao() as con:
        con.execute("UPDATE fila_envio SET proximo_em = 0 WHERE enviado_em IS NULL")

    def falha(*a, **k):
        raise ErroEnvio("Connection Closed")

    monkeypatch.setattr(operacao.evo, "enviar_texto", falha)
    assert operacao.drenar_fila(1, "barbearia") == 0
    assert db.contar_fila_envio() == 1
    pend = db.pendentes_envio(agora=_time.time() + 999)
    assert pend and int(pend[0]["tentativas"]) == 0

    # erro de negócio → incrementa tentativa
    with db.conexao() as con:
        con.execute("UPDATE fila_envio SET proximo_em = 0 WHERE enviado_em IS NULL")

    def falha_negocio(*a, **k):
        raise ErroEnvio("400: invalid number")

    monkeypatch.setattr(operacao.evo, "enviar_texto", falha_negocio)
    assert operacao.drenar_fila(1, "barbearia") == 0
    pend2 = db.pendentes_envio(agora=_time.time() + 999)
    assert pend2 and int(pend2[0]["tentativas"]) >= 1


def test_gemini_preserva_thought_signature():
    """Gemini 3.x exige thoughtSignature de volta no functionCall."""
    from barbearia.ia import _limpar_part, _sanitizar_historico

    part = _limpar_part({
        "functionCall": {"name": "lembrar_cliente", "args": {"nome": "Gui"}},
        "thoughtSignature": "abc123",
        "thought": "lixo interno",
    })
    assert part["thoughtSignature"] == "abc123"
    assert "thought" not in part

    quebrado = _sanitizar_historico([
        {"role": "user", "parts": [{"text": "sou o Gui"}]},
        {"role": "model", "parts": [{
            "functionCall": {"name": "lembrar_cliente", "args": {"nome": "Gui"}},
        }]},
        {"role": "user", "parts": [{
            "functionResponse": {"name": "lembrar_cliente", "response": {"ok": True}},
        }]},
        {"role": "user", "parts": [{"text": "quero corte"}]},
    ])
    assert not any("functionCall" in p for h in quebrado for p in h["parts"])
    assert not any("functionResponse" in p for h in quebrado for p in h["parts"])
    assert quebrado[-1]["parts"][0]["text"] == "quero corte"

    ok = _sanitizar_historico([
        {"role": "user", "parts": [{"text": "sou o Gui"}]},
        {"role": "model", "parts": [{
            "functionCall": {"name": "lembrar_cliente", "args": {"nome": "Gui"}},
            "thoughtSignature": "sig",
        }]},
        {"role": "user", "parts": [{
            "functionResponse": {"name": "lembrar_cliente", "response": {"ok": True}},
        }]},
    ])
    assert any("functionCall" in p for h in ok for p in h["parts"])
    assert any("functionResponse" in p for h in ok for p in h["parts"])


def test_guardrails_bloqueia_sistema_e_servico_fantasma():
    from barbearia import guardrails
    assert "sistema" not in guardrails.sanitizar_resposta(
        "Opa, meu sistema deu uma travada aqui").lower() or "confusão" in guardrails.sanitizar_resposta(
        "Opa, meu sistema deu uma travada aqui")
    s = guardrails.sanitizar_resposta("Temos progressiva e botox capilar sim!")
    assert "progressiva" not in s.lower() or "tem estes" in s.lower()
    assert "Corte" in guardrails.sanitizar_resposta("Corte fica R$ 35")
    fora = guardrails.sanitizar_resposta(
        "Boa ideia, uma compressa fria ou um soro geladinho ajuda. Desejo melhoras pro Rafael!")
    assert "soro" not in fora.lower() and "barbearia" in fora.lower()
    txt = persona.montar(None, None, True)
    assert "PROIBIDO" in txt and "FLUXO DE AGENDAMENTO" in txt
    assert "ESCOPO" in txt
    assert "EXEMPLOS DE CONVERSA" in txt and "ROTEIRO POR INTENÇÃO" in txt
    assert "FRASES RUINS" in txt and "Respostas curtas de confirmação" in txt
    assert "Inventar serviço" in txt or "invente serviço" in txt.lower() or "NÃO invente" in txt


def test_dica_sim_nao_curto():
    from barbearia.atendente import _dica_resposta_curta
    assert "confirmou" in _dica_resposta_curta("sim").lower()
    assert "confirmou" in _dica_resposta_curta("blz").lower()
    assert "confirmou" in _dica_resposta_curta("combinado").lower()
    assert "recusou" in _dica_resposta_curta("não").lower()
    assert "recusou" in _dica_resposta_curta("vou pensar").lower()
    assert _dica_resposta_curta("quero marcar sábado") is None
    amb = _dica_resposta_curta("sim", bloquear_sim=True).lower()
    assert "ambíguo" in amb or "opção" in amb or "opcao" in amb


def test_contexto_conversa_extrai_slots_e_intencao():
    from barbearia import contexto_conversa, guardrails
    dica_1h = contexto_conversa.dica_turno(
        "quero as 2 com o Rafael",
        [],
    )
    assert dica_1h and "hora=14:00" in dica_1h

    dica = contexto_conversa.dica_turno(
        "kero corte sabado 15h com o Rafael, sou o João",
        hist=[],
        cliente=None,
        pendentes=[],
    )
    assert dica and "marcar" in dica
    assert "serviço=Corte" in dica
    assert "barbeiro=Rafael" in dica
    assert "quando=" in dica and "hora=15:00" in dica
    assert "Não peça de novo" in dica

    hist = [{"role": "model", "parts": [{"text": "Prefere 14:00 ou 15:00?"}]}]
    amb = contexto_conversa.preparar_turno("pode", hist=hist, cliente={"nome": "João"}, pendentes=[])
    assert amb["coach"] and "mais de um horário" in amb["coach"].lower()
    assert amb["bloquear_sim_curto"] is True

    # "Preço" na fork tabela x marcar → força mostrar tabela, não pular pra marcar
    hist_fork = [{"role": "model", "parts": [{
        "text": "Beleza, José Raimundo. Quer ver a tabela de preços ou já quer marcar?",
    }]}]
    preco = contexto_conversa.preparar_turno(
        "Preço", hist=hist_fork, cliente={"nome": "José Raimundo"}, pendentes=[],
    )
    assert preco["intencao"] == "preco"
    assert any(i["tipo"] == "tabela" for i in preco["injecoes"])
    assert preco["coach"] and ("PROIBIDO" in preco["coach"] or "OBRIGATÓRIO" in preco["coach"])
    assert "PREÇOS/TABELA" in preco["coach"]

    marcar = contexto_conversa.preparar_turno(
        "já quero marcar", hist=hist_fork, cliente={"nome": "José Raimundo"}, pendentes=[],
    )
    assert marcar["intencao"] == "marcar"
    assert "não force a tabela" in marcar["coach"].lower()

    sim_amb = contexto_conversa.preparar_turno(
        "sim", hist=hist_fork, cliente={"nome": "José Raimundo"}, pendentes=[],
    )
    assert sim_amb["intencao"] == "fork_ambiguo" and sim_amb["bloquear_sim_curto"]

    vazia = contexto_conversa.preparar_turno(
        "Quais ?",
        hist=[{"role": "model", "parts": [{"text": "Quer marcar algum desses?"}]}],
        cliente={"nome": "José Raimundo"},
        pendentes=[],
    )
    assert vazia["intencao"] == "preco" and any(i["tipo"] == "tabela" for i in vazia["injecoes"])

    end = contexto_conversa.preparar_turno("onde fica?", hist=[], cliente=None, pendentes=[])
    assert end["intencao"] == "endereco" and any(i["tipo"] == "endereco" for i in end["injecoes"])

    func = contexto_conversa.preparar_turno("que horas abre?", hist=[], cliente=None, pendentes=[])
    assert func["intencao"] == "funcionamento" and any(
        i["tipo"] == "funcionamento" for i in func["injecoes"]
    )

    # guardrail: oferta vazia sem lista → completa com tabela
    corrigido = guardrails.sanitizar_resposta("Quer marcar algum desses?")
    assert "R$" in corrigido and "Quer marcar algum" in corrigido


def test_baloes():
    assert humanizar.em_baloes("**Oi!**\n\nTudo bem?") == ["Oi!", "Tudo bem?"]
    assert len(humanizar.em_baloes("a\n\nb\n\nc\n\nd")) == 3
    assert 0.2 < humanizar.tempo_digitando("oi") < 5
    assert humanizar.suavizar_tom("Claro! Beleza, Marcos.") == "Beleza, Marcos."
    assert "Perfeito" not in humanizar.em_baloes("Perfeito! Fechou às 14h.")[0]
    baloes_pin = humanizar.em_baloes("Fechado, Marcos! Sábado às 14:00.\n📍 Rua Exemplo, 123")
    assert len(baloes_pin) == 2 and "📍" in baloes_pin[1]
    txt = persona.montar(None, None, True)
    assert "MENTALIDADE DE ATENDIMENTO" in txt
    assert "Claro!" in txt  # anti-exemplo na persona
    assert "PERSONALIDADE" in txt
    assert "google_agenda" in txt.lower() or "Google Agenda" in txt
    assert "NUNCA diga que está marcado" in txt
    assert "JOGADAS DE MESTRE" in persona.montar(None, None, True)


def test_agendar_salva_no_app_e_tenta_google(monkeypatch):
    """Marcação fica no SQLite; se Google conectado, espelha e grava event_id."""
    chamados = []

    def fake_sync(agendamento_id, *, tentativas=2):
        chamados.append(agendamento_id)
        from barbearia import google_calendar as gcal
        gcal._guardar_event_id(agendamento_id, "evt-teste-123")
        return "evt-teste-123"

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csec")
    db.salvar_config("google_refresh_token", "refresh-fake")
    monkeypatch.setattr(
        "barbearia.google_calendar.sincronizar_agendamento", fake_sync,
    )
    r = agenda.agendar(TEL, "Marcos", SABADO, "09:00", "Corte", "Rafael")
    assert r["ok"] and r["salvo_no_app"] is True
    assert r["google_agenda"] is True
    assert chamados == [r["id"]]
    with db.conexao() as con:
        row = con.execute(
            "SELECT status, google_event_id FROM agendamentos WHERE id = ?",
            (r["id"],),
        ).fetchone()
    assert row["status"] == "confirmado" and row["google_event_id"] == "evt-teste-123"


def test_agendar_sem_google_ainda_salva_no_app(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    r = agenda.agendar(TEL, "Marcos", SABADO, "10:00", "Corte", "Rafael")
    assert r["ok"] and r["salvo_no_app"] is True
    assert r["google_agenda"] is False
    assert agenda.agendamentos_futuros(TEL)


def test_cancelar_remove_do_google(monkeypatch):
    removidos = []
    monkeypatch.setattr(
        "barbearia.google_calendar.remover_agendamento",
        lambda ag_id: removidos.append(ag_id),
    )
    ag = agenda.agendar(TEL, "Marcos", SABADO, "11:00", "Corte", "Rafael")
    agenda.cancelar(TEL, ag["id"])
    assert removidos == [ag["id"]]
    assert agenda.agendamentos_futuros(TEL) == []


def test_google_pula_sync_se_nada_mudou(monkeypatch):
    """Cota grátis: não chama a API de novo se fingerprint for o mesmo."""
    from barbearia import google_calendar as gcal

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csec")
    db.salvar_config("google_refresh_token", "refresh-fake")
    sync_real = gcal.sincronizar_agendamento
    monkeypatch.setattr(gcal, "sincronizar_agendamento", lambda *a, **k: None)
    ag = agenda.agendar(TEL, "Marcos", SABADO, "14:00", "Corte", "Rafael")
    monkeypatch.setattr(gcal, "sincronizar_agendamento", sync_real)

    gcal._guardar_event_id(ag["id"], "evt-abc")
    with db.conexao() as con:
        row = dict(con.execute(
            "SELECT * FROM agendamentos WHERE id = ?", (ag["id"],),
        ).fetchone())
    db.salvar_config(gcal._fp_chave(ag["id"]), gcal._fingerprint(row))

    chamadas = []

    def fake_request(*a, **k):
        chamadas.append((a, k))
        raise AssertionError("não deveria chamar a API")

    monkeypatch.setattr(gcal, "_access_token", lambda: "tok")
    monkeypatch.setattr(gcal, "_request_com_backoff", fake_request)
    assert gcal.sincronizar_agendamento(ag["id"]) == "evt-abc"
    assert chamadas == []

    def ok_put(method, url, **k):
        class R:
            status_code = 200
            text = ""

            def raise_for_status(self):
                return None

            def json(self):
                return {"id": "evt-abc"}

        chamadas.append(method)
        return R()

    monkeypatch.setattr(gcal, "_request_com_backoff", ok_put)
    assert gcal.sincronizar_agendamento(ag["id"], forcar=True) == "evt-abc"
    assert "PUT" in chamadas

    st = gcal.status_conexao()
    assert st["conectado"] and "calendar.events" in st["escopos"]
    assert "1M" in st["cota"] or "cota" in st["cota"].lower()


# ---------------- versão 2: boas maneiras e novas funções ----------------
def test_feriado_e_folga_pelo_dono(monkeypatch):
    monkeypatch.setenv("TELEFONE_DONO", "dono")
    agenda.agendar(TEL, "Marcos", SABADO, "09:00", "Corte", "Rafael")
    bot = Atendente(FakeIA([]))
    r = bot.responder("dono", "#folga 21/11 Rafael")[0]
    assert "Marcos" in r  # avisa que já tinha cliente marcado
    assert "Rafael" not in agenda.horarios_livres(SABADO, "Corte")["livres_por_barbeiro"]
    bot.responder("dono", f"#fechar {QUARTA} Feriado municipal")
    fechado = agenda.horarios_livres(QUARTA, "Corte")
    assert fechado["fechado"] and "Feriado municipal" in fechado["mensagem"]
    assert "liberado" in bot.responder("dono", f"#abrir {QUARTA}")[0]
    assert "livres_por_barbeiro" in agenda.horarios_livres(QUARTA, "Corte")


def test_avaliacao_pos_atendimento(monkeypatch):
    from barbearia import autonomia

    monkeypatch.setenv("TELEFONE_DONO", "dono")
    # texto fixo: montar_aviso não consome o FakeIA (estilo ia chamaria Gemini antes)
    autonomia.salvar_pos({"estilo": "fixo", "modo": "automatico"})
    agenda.agendar(TEL, "Marcos Lima", SABADO, "09:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 21, 10, 45))
    enviados = []
    ia = FakeIA([("registrar_avaliacao", {"nota": 2, "comentario": "demorou muito"}),
                 "Poxa, Marcos, me desculpa pela demora. Vou repassar pro dono, obrigado por avisar."])
    bot = Atendente(ia, enviar=lambda t, m: enviados.append((t, m)))
    assert bot.enviar_programadas() == 1
    assert enviados[0][0] == TEL and "1 a 5" in enviados[0][1] and "Marcos" in enviados[0][1]
    bot.responder(TEL, "2, demorou muito")
    # a IA sabia que estava respondendo ao pedido de avaliação
    turno = next(c for c in ia.chamadas if "NÃO cumprimente" in c[0])
    assert "1 a 5" in turno[1][-1]["parts"][0]["text"]
    assert enviados[-1][0] == "dono" and "2/5" in enviados[-1][1]  # nota baixa avisa o dono
    assert "demorou muito" in bot.responder("dono", "#avaliacoes")[0]


def test_pos_avaliacao_respeita_sem_bot(monkeypatch):
    from barbearia import autonomia

    autonomia.salvar_pos({"estilo": "fixo", "modo": "automatico"})
    agenda.agendar(TEL, "Marcos", SABADO, "09:00", "Corte", "Rafael")
    db.adicionar_sem_bot(TEL, "particular")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 21, 10, 45))
    assert Atendente(FakeIA([])).mensagens_programadas() == []
    with db.conexao() as con:
        row = con.execute(
            "SELECT pedido_avaliacao FROM agendamentos WHERE salao_id = 1 AND telefone = ?",
            (TEL,),
        ).fetchone()
    assert row and row["pedido_avaliacao"] == 1  # marca p/ não insistir, mas não envia


def test_cliente_que_pede_para_parar_nao_recebe_mais(monkeypatch):
    agenda.agendar(TEL, "Ana", "2026-11-20", "15:00", "Corte", "Rafael")
    ferramentas.executar("preferencia_mensagens", {"aceita": False}, TEL)
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 19, 19, 0))
    assert Atendente(FakeIA([])).mensagens_programadas() == []


def test_horario_de_silencio(monkeypatch):
    agenda.agendar(TEL, "Ana", "2026-11-20", "09:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 19, 22, 0))
    assert Atendente(FakeIA([])).mensagens_programadas() == []


def test_followup_conversa_esquecida(monkeypatch):
    """Conversa parada no meio do agendamento recebe um toque; não repete; respeita quem já marcou."""
    import time as _time

    from barbearia import autonomia

    autonomia.salvar_followup({"modo": "automatico"})
    ia = FakeIA([
        ("ver_horarios_livres", {"data": SABADO, "servico": "Corte", "barbeiro": "Rafael"}),
        "Sábado com o Rafael tenho 08:00 e 09:00.\n\nQual fica melhor?",
    ])
    bot = Atendente(ia)
    bot.responder(TEL, "tem horário sábado com o rafael?")
    # simula silêncio além do follow-up de papo aberto (~12 min)
    hist, _, _ = db.carregar_conversa(TEL)
    parado = _time.time() - 20 * 60
    db.salvar_conversa(TEL, hist, parado)

    msgs = bot.mensagens_programadas()
    assert len(msgs) == 1 and msgs[0][0] == TEL
    assert "marcar" in msgs[0][1].lower() or "horário" in msgs[0][1].lower() or "decidir" in msgs[0][1].lower()
    assert bot.mensagens_programadas() == []  # não martela

    # se já agendou, não manda follow-up de conversa (só lembretes de agenda, se houver)
    agenda.agendar(TEL, "Marcos", SABADO, "09:00", "Corte", "Rafael")
    db.salvar_conversa(TEL, hist, _time.time() - 20 * 60)
    db.marcar_followup(TEL, 0)  # libera de novo
    msgs2 = Atendente(FakeIA([])).mensagens_programadas()
    assert not any("ainda quer marcar" in m[1].lower() or "conseguiu decidir" in m[1].lower()
                   for m in msgs2)


def test_followup_cliente_sem_resposta_do_bot():
    """Se o cliente falou e o bot não devolveu texto, retoma em ~90s."""
    import time as _time

    from barbearia import autonomia
    from barbearia.atendente import _cliente_aguardando_resposta

    autonomia.salvar_followup({"modo": "automatico"})
    hist = [{"role": "user", "parts": [{"text": "quero marcar corte"}]}]
    assert _cliente_aguardando_resposta(hist) is True
    db.salvar_conversa(TEL, hist, _time.time() - 120)
    db.marcar_followup(TEL, 0)
    msgs = Atendente(FakeIA([])).mensagens_programadas()
    assert len(msgs) == 1 and msgs[0][0] == TEL
    assert "tô aqui" in msgs[0][1].lower() or "demora" in msgs[0][1].lower() or "voltei" in msgs[0][1].lower()


def test_followup_e_lembrete_desligados_por_padrao():
    from barbearia import autonomia

    assert autonomia.lembrete().get("modo") == "manual"
    assert autonomia.pos().get("modo") == "off"
    assert autonomia.followup().get("modo") == "off"
    assert autonomia.fila().get("avisar_espera") is False
    assert Atendente(FakeIA([])).mensagens_programadas() == []


def test_garantir_disparos_seguros_limpa_fila_uma_vez():
    from barbearia import autonomia

    autonomia.salvar_lembrete({"modo": "automatico"})
    autonomia.salvar_pos({"modo": "automatico"})
    autonomia.salvar_followup({"modo": "automatico"})
    autonomia.salvar_fila({"avisar_espera": True})
    autonomia.salvar_retencao({"modo": "automatico"})
    db.enfileirar_envio(TEL, "spam antigo", delay_seg=0)
    assert autonomia.garantir_disparos_seguros() is True
    assert autonomia.lembrete()["modo"] == "manual"
    assert autonomia.pos()["modo"] == "off"
    assert autonomia.followup()["modo"] == "off"
    assert autonomia.fila()["avisar_espera"] is False
    assert autonomia.retencao()["modo"] == "off"
    assert db.contar_fila_envio() == 0
    assert autonomia.garantir_disparos_seguros() is False  # só uma vez


def test_fila_e_followup_nao_saem_depois_de_trocar_qr(monkeypatch):
    """Mensagem/conversa do chip antigo não dispara no aparelho novo do QR."""
    import time as _time

    from barbearia import autonomia, operacao

    autonomia.salvar_followup({"modo": "automatico"})
    db.enfileirar_envio(
        TEL, "oi do chip antigo", instance="barbearia",
        wa_numero="5575999990000", delay_seg=0,
    )
    with db.conexao() as con:
        con.execute("UPDATE fila_envio SET proximo_em = 0 WHERE enviado_em IS NULL")

    monkeypatch.setattr(operacao.evo, "estado_conexao", lambda instance=None: "open")
    monkeypatch.setattr(operacao.evo, "numero_conectado", lambda instance=None: "5575888880000")
    enviados = []
    monkeypatch.setattr(
        operacao.evo, "enviar_texto",
        lambda n, t, instance=None: enviados.append((n, t)),
    )
    assert operacao.drenar_fila(1, "barbearia") == 0
    assert enviados == []
    assert db.contar_fila_envio() == 0  # descartada, não reenviada

    # conversa parada no chip antigo → follow-up não manda no chip novo
    hist = [
        {"role": "user", "parts": [{"text": "quero marcar"}]},
        {"role": "model", "parts": [{"text": "Qual horário prefere?"}]},
        {"role": "user", "parts": [{"text": "ainda pensando"}]},
    ]
    parado = _time.time() - 20 * 60
    db.salvar_conversa(TEL, hist, parado)
    db.marcar_wa_conversa(TEL, "5575999990000")
    db.marcar_followup(TEL, 0)
    db.salvar_wa_conectado("5575888880000")
    msgs = Atendente(FakeIA([])).mensagens_programadas()
    assert msgs == []


def test_persona_sempre_ve_agendamentos_pendentes():
    agenda.agendar(TEL, "Marcos", SABADO, "09:00", "Corte", "Rafael")
    pend = agenda.agendamentos_futuros(TEL)
    txt = persona.montar(db.obter_cliente(TEL), None, False, pendentes=pend)
    assert "09:00" in txt and "Rafael" in txt and "Horários já marcados" in txt
    assert "retome de onde parou" in persona.montar(None, None, True, pendentes=[])


def test_apagar_dados(monkeypatch):
    ia = FakeIA([
        ("apagar_meus_dados", {}),  # 1ª vez: o servidor barra, ninguém confirmou ainda
        "Vou apagar seus dados e horários. Confirma?",
        ("apagar_meus_dados", {}),
        "Pronto, apaguei seus dados. Qualquer coisa é só chamar!",
    ])
    bot = Atendente(ia)
    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    db.salvar_cliente(TEL, nome="Ana")
    bot.responder(TEL, "quero apagar meus dados")
    assert db.obter_cliente(TEL) is not None  # não apagou sem o "sim"
    bot.responder(TEL, "sim")
    assert db.obter_cliente(TEL) is None
    assert db.carregar_conversa(TEL)[0] == []
    assert agenda.agendamentos_futuros(TEL) == []


def test_anti_spam():
    bot = Atendente(FakeIA(["ok"] * 20))
    respostas = [bot.responder(TEL, f"msg {i}") for i in range(14)]
    assert all(respostas[:12]) and respostas[12] == [] and respostas[13] == []


def test_texto_gigante_e_cortado():
    ia = FakeIA(["ok"])
    Atendente(ia).responder(TEL, "a" * 10000)
    assert len(ia.chamadas[0][1][-1]["parts"][0]["text"]) == atendente.MAX_CARACTERES


def test_banco_antigo_e_migrado(tmp_path, monkeypatch):
    import sqlite3
    caminho = tmp_path / "antigo.db"
    con = sqlite3.connect(caminho)
    con.execute("CREATE TABLE clientes (telefone TEXT PRIMARY KEY, nome TEXT, barbeiro_preferido TEXT, "
                "observacoes TEXT, criado_em TEXT)")
    con.commit()
    con.close()
    monkeypatch.setattr(db, "CAMINHO_BANCO", str(caminho))
    db.criar_tabelas()
    assert db.aceita_mensagens("qualquer")


def _csrf(client) -> str:
    import painel
    tok = client.cookies.get(painel.COOKIE_CSRF) or ""
    if not tok:
        client.get("/login")
        tok = client.cookies.get(painel.COOKIE_CSRF) or ""
    return tok


def _post(client, url, data=None, files=None, **kwargs):
    """POST com CSRF (TestClient não roda o JS que injeta o token)."""
    payload = dict(data or {})
    payload["csrf_token"] = _csrf(client)
    return client.post(url, data=payload, files=files, **kwargs)


def _login_painel(client, senha="s3nha"):
    client.get("/login")  # grava cookie CSRF
    r = client.post("/login", data={"senha": senha, "next": "/"}, follow_redirects=False)
    assert r.status_code == 303
    client.get("/")  # página logada + CSRF fresco
    return client


def test_login_usuario_ignora_maiuscula(monkeypatch):
    from fastapi.testclient import TestClient

    import painel
    from barbearia import contas

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    assert contas.autenticar("DONO", "s3nha")["username"] == "dono"
    c = TestClient(painel.app)
    r = c.post("/login", data={"username": "DoNo", "senha": "s3nha", "next": "/"},
               follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "Maiúscula ou minúscula" in c.get("/login").text


def test_csrf_bloqueia_post_sem_token(monkeypatch):
    from fastapi.testclient import TestClient

    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    c = TestClient(painel.app)
    _login_painel(c)
    assert 'name="csrf-token"' in c.get("/salao").text
    r = c.post(
        "/salao",
        data={"nome": "Hack", "endereco": "x", "telefone_dono": "5575999990000"},
        follow_redirects=False,
    )
    assert r.status_code == 403
    assert "formulário inválido" in r.text.lower() or "expirou" in r.text.lower()
    # com token bate e redireciona
    r = _post(
        c, "/salao",
        data={"nome": "Ok CSRF", "endereco": "Rua B, 2", "telefone_dono": "5575999990000"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and db.nome_salao() == "Ok CSRF"


def test_tabela_servicos_banco_e_ferramenta():
    assert "Corte" in db.listar_servicos()
    db.salvar_servicos({"Corte social": (40.0, 30), "Barba": (28.0, 25)})
    assert db.listar_servicos()["Corte social"] == (40.0, 30)
    assert agenda.achar_servico("corte social") == "Corte social"
    r = ferramentas.executar("ver_tabela_servicos", {}, TEL)
    assert any(s["servico"] == "Barba" and s["preco"] == 28.0 for s in r["servicos"])
    assert "R$" in r["texto"]


def test_cep_preenche_endereco(monkeypatch):
    from barbearia import cep

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "logradouro": "Rua Conselheiro Franco",
                "bairro": "Centro",
                "localidade": "Feira de Santana",
                "uf": "BA",
            }

    monkeypatch.setattr(cep.requests, "get", lambda *a, **k: _Resp())
    r = cep.buscar_cep("01001-000")
    assert r["ok"] is True
    assert r["cidade"] == "Feira de Santana"
    assert r["uf"] == "BA"
    assert "Conselheiro" in r["logradouro"]
    montado = cep.montar_endereco(
        logradouro=r["logradouro"],
        numero="100",
        bairro=r["bairro"],
        cidade=r["cidade"],
        uf=r["uf"],
    )
    assert "100" in montado and "Feira de Santana/BA" in montado
    db.salvar_endereco(montado, partes={
        "cep": r["cep"], "numero": "100", "logradouro": r["logradouro"],
        "bairro": r["bairro"], "cidade": r["cidade"], "uf": r["uf"],
    })
    assert db.endereco_partes()["cep"] == "01001-000"
    assert db.endereco_partes()["numero"] == "100"


def test_api_cep_painel(monkeypatch):
    from fastapi.testclient import TestClient

    import painel as painel_mod
    from barbearia import cep

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "logradouro": "Rua Teste",
                "bairro": "Bairro",
                "localidade": "Feira de Santana",
                "uf": "BA",
            }

    monkeypatch.setattr(cep.requests, "get", lambda *a, **k: _Resp())
    c = TestClient(painel_mod.app)
    sem_login = c.get("/api/cep/44080025")
    # Sem sessão: login HTML (200) ou redirect — nunca o JSON do CEP.
    if sem_login.headers.get("content-type", "").startswith("application/json"):
        assert sem_login.status_code in (401, 403)
    else:
        assert "CEP" not in sem_login.text or "login" in sem_login.text.lower() or sem_login.status_code in (303, 302, 401)
    _login_painel(c)
    r = c.get("/api/cep/44080025")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["cidade"] == "Feira de Santana"
    html = c.get("/salao").text
    assert "CEP" in html and "Buscar CEP" in html
    assert 'name="cep"' in html or "name=cep" in html


def test_endereco_e_profissionais_banco():
    db.salvar_endereco("Av. Central, 10")
    assert db.endereco() == "Av. Central, 10"
    db.salvar_barbeiros([
        {"nome": "João", "especialidade": "social", "folgas": [0]},
        {"nome": "Maria", "especialidade": "barba", "folgas": []},
    ])
    assert "João" in db.listar_barbeiros()
    assert agenda.achar_barbeiro("joao") == "João"
    assert 0 in db.listar_barbeiros()["João"]["folgas"]
    assert "João" in db.tabela_barbeiros_texto()
    db.adicionar_barbeiro("Pedro", "platinado")
    assert "Pedro" in db.listar_barbeiros()
    assert db.remover_barbeiro("Maria") is True
    assert "Maria" not in db.listar_barbeiros()


def test_nome_salao_painel_e_banco():

    assert db.nome_salao() == "Meu Salão"
    db.salvar_config("nome_salao", "Barbearia Teste")
    assert db.nome_salao() == "Barbearia Teste"


def test_logo_salao_upload_e_chip(monkeypatch):
    """Dono sobe a logo do salão; o chip do topo troca a letrinha pela imagem."""
    from fastapi.testclient import TestClient

    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    c = TestClient(painel.app)
    _login_painel(c)
    html = c.get("/salao").text
    assert "Logo do salão" in html
    assert 'enctype="multipart/form-data"' in html
    assert 'name="logo"' in html or "name=logo" in html
    # chip ainda é letra antes do upload
    home = c.get("/").text
    assert 'class="owner-chip"' in home
    assert 'class="brand-mark salao"' not in home
    assert db.caminho_logo() is None

    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
        b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    r = _post(
        c,
        "/salao",
        data={
            "nome": "Navalha Logo",
            "endereco": "Rua A, 1",
            "telefone_dono": "5575981829675",
        },
        files={"logo": ("marca.png", png, "image/png")},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert db.obter_config("logo_salao") == "png"
    path = db.caminho_logo()
    assert path and path.replace("\\", "/").endswith("1.png")
    with open(path, "rb") as fh:
        assert fh.read()[:8] == b"\x89PNG\r\n\x1a\n"

    logo = c.get("/logo-salao")
    assert logo.status_code == 200
    assert logo.headers["content-type"].startswith("image/png")
    assert logo.content[:4] == b"\x89PNG"

    home = c.get("/").text
    assert 'class="brand-mark salao"' in home and "/logo-salao" in home
    assert "Navalha Logo" in home or "Navalha Logo" in c.get("/salao").text

    # lixo rejeitado
    r = _post(
        c,
        "/salao",
        data={
            "nome": "Navalha Logo",
            "endereco": "Rua A, 1",
            "telefone_dono": "5575981829675",
        },
        files={"logo": ("x.txt", b"nao-e-imagem", "text/plain")},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "erro=" in r.headers["location"]
    assert db.caminho_logo()  # logo antiga permanece

    # remover
    r = _post(
        c,
        "/salao",
        data={
            "nome": "Navalha Logo",
            "endereco": "Rua A, 1",
            "telefone_dono": "5575981829675",
            "remover_logo": "1",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert db.caminho_logo() is None
    assert c.get("/logo-salao").status_code == 404
    assert 'class="brand-mark salao"' not in c.get("/").text


def test_detectar_ext_logo_rejeita_grande():
    with pytest.raises(ValueError, match="2 MB"):
        db.detectar_ext_logo(b"\x89PNG\r\n\x1a\n" + b"x" * (2 * 1024 * 1024 + 1))


def test_painel(monkeypatch):
    from fastapi.testclient import TestClient

    import painel
    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    agenda.agendar(TEL, "<script>alert(1)</script>", SABADO, "09:00", "Corte", "Rafael")
    c = TestClient(painel.app)
    # sem login: redireciona para página HTML (não JSON)
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and "/login" in r.headers["location"]
    login_html = c.get("/login").text
    assert "Entrar" in login_html and "Senha" in login_html
    assert 'class="auth-stage"' in login_html and 'class="auth-brand"' in login_html
    assert 'src="/static/logo-agendbarber-claro.png"' in login_html
    assert c.get("/static/logo-agendbarber-claro.png").status_code == 200
    assert c.get("/static/logo-agendbarber.png").status_code == 200
    assert c.get("/static/favicon.ico").status_code == 200
    assert c.get("/static/capa-agendbarber.png").status_code == 200
    assert c.get("/static/icons/icon-512-maskable.png").status_code == 200
    assert 'href="/cadastro"' not in login_html
    assert "admin" in login_html.lower() and "usuário" in login_html.lower()
    assert c.get("/cadastro", follow_redirects=False).status_code == 303
    assert "/login" in c.get("/cadastro", follow_redirects=False).headers["location"]
    assert c.post("/login", data={"senha": "errada", "next": "/"}).status_code == 200
    assert "Senha incorreta" in c.post("/login", data={"senha": "errada", "next": "/"}).text
    _login_painel(c)
    assert "Agendbarber" in c.get("/login").text or "Agendbarber" in c.get("/").text
    r = c.get(f"/?data={SABADO}")
    assert r.status_code == 200 and "R$ 35,00" in r.text
    assert 'class="agenda-dia"' in r.text or "class=agenda-dia" in r.text
    assert "Cancelar" in r.text  # ação essencial visível (não cortada em tabela)
    assert 'aria-label="Outros dias"' in r.text  # faixa para trocar de dia
    assert f'href="/?data={SABADO}"' in r.text
    assert "<script>alert" not in r.text and "&lt;script&gt;" in r.text  # protegido contra XSS
    # menu lateral + atalhos + PWA (sem fila longa de abas)
    assert 'id="nav-toggle"' in r.text and "Menu" in r.text
    assert 'class="nav-bottom"' in r.text
    assert "Agenda" in r.text and "Estoque" in r.text and "WhatsApp" in r.text
    assert 'href="/salao"' in r.text and "Perfil" in r.text
    assert 'class="nav-drawer"' in r.text
    assert "nav-grupo" in r.text and "Dia a dia" in r.text
    assert 'rel="manifest"' in r.text and "/sw.js" in r.text
    assert c.get("/static/manifest.webmanifest").status_code == 200
    assert c.get("/static/icons/icon-192.png").status_code == 200
    assert c.get("/sw.js").status_code == 200
    assert "serviceWorker" in r.text
    # nome + endereço + WhatsApp do dono pelo painel
    assert c.get("/salao").status_code == 200 and "Nome do salão" in c.get("/salao").text
    assert "WhatsApp do dono" in c.get("/salao").text
    assert "CEP" in c.get("/salao").text
    r = _post(c,
        "/salao",
        data={
            "nome": "Navalha & Cia",
            "endereco": "Rua A, 1 - Centro - Feira de Santana/BA",
            "telefone_dono": "557581829675",
            "cep": "44080-025",
            "logradouro": "Rua A",
            "numero": "1",
            "bairro": "Centro",
            "cidade": "Feira de Santana",
            "uf": "BA",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and db.nome_salao() == "Navalha & Cia"
    assert "Rua A" in db.endereco()
    assert db.endereco_partes()["cep"] == "44080-025"
    # Sem o 9 no cadastro antigo → normaliza ao salvar
    assert db.telefone_dono_cadastrado() == "5575981829675"
    assert "Navalha &amp; Cia" in c.get("/").text or "Navalha & Cia" in c.get("/").text
    # profissionais: listar, adicionar, remover
    assert c.get("/profissionais").status_code == 200 and "Adicionar profissional" in c.get("/profissionais").text
    assert "Remover" in c.get("/profissionais").text
    r = _post(c, "/profissionais/adicionar", data={"nome": "Ana", "especialidade": "sobrancelha"},
               follow_redirects=False)
    assert r.status_code == 303 and "ok=add" in r.headers["location"]
    assert "Ana" in db.listar_barbeiros()
    r = _post(c, "/profissionais/remover", data={"nome": "Thiago"}, follow_redirects=False)
    assert r.status_code == 303 and "ok=rm" in r.headers["location"]
    assert "Thiago" not in db.listar_barbeiros()
    # salvar alterações (folgas)
    nomes = list(db.listar_barbeiros())
    r = _post(c,
        "/profissionais",
        data={
            "nome": nomes,
            "especialidade": [db.listar_barbeiros()[n].get("especialidade", "") for n in nomes],
            "folga_0": ["1"],
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and "ok=1" in r.headers["location"]
    assert 1 in db.listar_barbeiros()[nomes[0]]["folgas"]
    # sem chat (números particulares)
    assert c.get("/sem-chat").status_code == 200 and "Sem chat" in c.get("/sem-chat").text
    r = _post(c, "/sem-chat/adicionar", data={"telefone": "75988887777", "nome": "Amiga"},
               follow_redirects=False)
    assert r.status_code == 303 and db.eh_sem_bot("75988887777")
    r = _post(c, "/sem-chat/remover", data={"telefone": "75988887777"}, follow_redirects=False)
    assert r.status_code == 303 and not db.eh_sem_bot("75988887777")
    # serviços: preço + tempo (min) — agenda usa a duração
    servicos_html = c.get("/servicos")
    assert servicos_html.status_code == 200
    assert "Serviços" in servicos_html.text
    assert "Tempo (min)" in servicos_html.text
    assert "Adicionar serviço" in servicos_html.text
    assert "Remover" in servicos_html.text
    r = _post(c,
        "/servicos/adicionar",
        data={"nome": "Corte kids", "preco": "40", "minutos": "30"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "ok=add" in r.headers["location"]
    assert "Corte kids" in db.listar_servicos()
    r = _post(c,
        "/servicos",
        data={
            "nome": ["Corte", "Barba", "Corte kids"],
            "preco": ["42", "22.5", "40"],
            "minutos": ["45", "25", "30"],
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and "ok=1" in r.headers["location"]
    assert db.listar_servicos()["Corte"] == (42.0, 45)
    assert db.listar_servicos()["Barba"] == (22.5, 25)
    r = _post(c, "/servicos/remover", data={"nome": "Corte kids"}, follow_redirects=False)
    assert r.status_code == 303 and "ok=rm" in r.headers["location"]
    assert "Corte kids" not in db.listar_servicos()
    # estoque: itens físicos da barbearia
    est_html = c.get("/estoque")
    assert est_html.status_code == 200 and "Estoque" in est_html.text
    assert "Adicionar item" in est_html.text
    r = _post(c,
        "/estoque/adicionar",
        data={
            "nome": "Pomada matte",
            "quantidade": "5",
            "unidade": "un",
            "minimo": "2",
            "observacao": "preta",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and "ok=add" in r.headers["location"]
    itens = db.listar_estoque()
    assert len(itens) == 1 and itens[0]["nome"] == "Pomada matte"
    item_id = itens[0]["id"]
    r = _post(c,
        "/estoque/salvar",
        data={
            "id": str(item_id),
            "nome": "Pomada matte",
            "quantidade": "1",
            "unidade": "un",
            "minimo": "2",
            "observacao": "preta",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and "ok=1" in r.headers["location"]
    assert db.listar_estoque()[0]["quantidade"] == 1
    assert len(db.estoque_baixo()) == 1
    r = _post(c, "/estoque/apagar", data={"id": str(item_id)}, follow_redirects=False)
    assert r.status_code == 303 and "ok=rm" in r.headers["location"]
    assert db.listar_estoque() == []
    # despesas + agenda Google (ICS)
    assert c.get("/despesas").status_code == 200 and "Despesas" in c.get("/despesas").text
    r = _post(c,
        "/despesas/adicionar",
        data={"data": SABADO, "descricao": "Aluguel", "valor": "100", "categoria": "fixo"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and db.total_despesas_mes("2026-11") == 100
    monkeypatch.setenv("CALENDARIO_TOKEN", "tokensecreto123")
    integ = c.get("/integracoes")
    assert integ.status_code == 200 and "Google Agenda" in integ.text
    assert "ICS" in integ.text or "Feed ICS" in integ.text
    # sem OAuth configurado: aviso; com client id: botão conectar
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "x.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "segredo")
    monkeypatch.setenv(
        "GOOGLE_REDIRECT_URI",
        "https://barbergestao.universalizeautomacao.com.br/integracoes/google/callback",
    )
    integ2 = c.get("/integracoes")
    assert "Conectar Google Agenda" in integ2.text
    r = c.get("/integracoes/google/conectar", follow_redirects=False)
    assert r.status_code == 303 and "accounts.google.com" in r.headers["location"]

    # Conectado: mostra calendário embutido + lista (não a tela só de setup)
    from barbearia import google_calendar as gcal

    monkeypatch.setattr(
        gcal, "status_conexao",
        lambda: {
            "configurado": True,
            "conectado": True,
            "email": "dono@exemplo.com",
            "escopos": "",
            "ultimo_sync": "2026-12-02T10:00:00",
            "cota": "",
        },
    )
    monkeypatch.setattr(
        gcal, "listar_eventos",
        lambda dias=14, limite=40: [{
            "id": "evt1",
            "titulo": "Corte · Rafael",
            "inicio": "2026-12-03T14:00:00-03:00",
            "fim": "2026-12-03T14:30:00-03:00",
            "dia_inteiro": False,
            "html_link": "https://calendar.google.com/event?eid=x",
            "local": "",
        }],
    )
    integ3 = c.get("/integracoes")
    assert integ3.status_code == 200
    assert "calendar/embed" in integ3.text
    assert "Corte · Rafael" in integ3.text
    assert "Abrir no Google Agenda" in integ3.text
    assert "Desconectar Google Agenda" in integ3.text
    assert "action=/integracoes/google/desconectar" in integ3.text.replace('"', "")
    assert "Conectar Google Agenda" not in integ3.text

    chamado = {"n": 0}

    def _fake_desconectar():
        chamado["n"] += 1

    monkeypatch.setattr(gcal, "desconectar", _fake_desconectar)
    r = _post(c, "/integracoes/google/desconectar", follow_redirects=False)
    assert r.status_code == 303 and "ok=desconectado" in r.headers["location"]
    assert chamado["n"] == 1

    tok1 = painel._token_calendario_salao(1)
    assert tok1 and len(tok1) == 32
    ics = c.get(f"/calendario/1/{tok1}.ics")
    assert ics.status_code == 200 and "BEGIN:VCALENDAR" in ics.text and "Corte" in ics.text
    assert c.get("/calendario/1/errado.ics").status_code == 404
    # token do salão 1 não abre salão 2 (mesmo segredo no .env)
    assert c.get(f"/calendario/2/{tok1}.ics").status_code == 404
    assert painel._token_calendario_salao(2) != tok1
    r = _post(c, "/bloquear", data={"data": QUARTA, "barbeiro": "", "motivo": "Feriado"},
               follow_redirects=False)
    assert r.status_code == 303 and agenda.horarios_livres(QUARTA, "Corte")["fechado"]
    assert "Data inválida" in c.get("/?data=xx").text


def test_google_url_embed_e_listar_eventos(monkeypatch):
    from barbearia import google_calendar as gcal

    assert gcal.url_embed_calendario("davialves.300920@gmail.com")
    assert "src=davialves.300920%40gmail.com" in gcal.url_embed_calendario("davialves.300920@gmail.com")
    assert gcal.url_abrir_google().startswith("https://calendar.google.com/")

    class _Resp:
        status_code = 200

        def json(self):
            return {
                "items": [{
                    "id": "1",
                    "summary": "Barba",
                    "htmlLink": "https://calendar.google.com/event?eid=1",
                    "start": {"dateTime": "2026-12-04T10:00:00-03:00"},
                    "end": {"dateTime": "2026-12-04T10:30:00-03:00"},
                    "location": "Salão",
                }],
            }

    monkeypatch.setattr(gcal, "_access_token", lambda: "tok")
    monkeypatch.setattr(gcal.requests, "get", lambda *a, **k: _Resp())
    evs = gcal.listar_eventos(7)
    assert len(evs) == 1 and evs[0]["titulo"] == "Barba" and evs[0]["local"] == "Salão"



def test_painel_whatsapp_qr(monkeypatch):
    """Página do QR: autentica, mostra status e PNG da Evolution — sem conversas."""
    from fastapi.testclient import TestClient

    import painel
    from barbearia import evolution as evo

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    monkeypatch.setattr(
        evo, "status_para_painel",
        lambda instance=None: {"conectado": False, "temQr": True, "idadeQrSegundos": 2},
    )
    monkeypatch.setattr(evo, "qr_png_bytes", lambda instance=None: b"\x89PNG\r\n\x1a\nfake")

    c = TestClient(painel.app)
    assert c.get("/whatsapp", follow_redirects=False).status_code == 303
    _login_painel(c)
    r = c.get("/whatsapp")
    assert r.status_code == 200
    assert "Escaneie o QR" in r.text and 'src="/whatsapp/qr.png' in r.text
    assert "20 segundos" in r.text
    assert "conversa" not in r.text.lower()
    png = c.get("/whatsapp/qr.png")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")

    monkeypatch.setenv("TELEFONE_DONO", "557581829675")  # sem o 9 → normaliza na leitura
    monkeypatch.setattr(
        evo, "status_para_painel",
        lambda instance=None: {"conectado": True, "temQr": False, "numero": "5575999990000"},
    )
    monkeypatch.setattr(evo, "numero_conectado", lambda instance=None: "5575999990000")
    r = c.get("/whatsapp")
    assert r.status_code == 200 and "Conectado" in r.text
    assert "(75) 99999-0000" in r.text  # aparelho do QR (formatado)
    assert "(75) 98182-9675" in r.text   # dono cadastrado (com 9, formatado)
    assert "Desconectar celular" in r.text
    assert 'action="/whatsapp/desconectar"' in r.text or "action=/whatsapp/desconectar" in r.text

    chamado = {"logout": 0, "conectar": 0}
    evo._qr_cache.clear()

    def _logout(instance=None):
        chamado["logout"] += 1
        evo._limpar_qr_cache(instance)

    def _conectar(instance=None):
        chamado["conectar"] += 1
        return {"base64": "data:image/png;base64,QUFBQQ=="}

    monkeypatch.setattr(evo, "logout", _logout)
    monkeypatch.setattr(evo, "conectar", _conectar)
    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "connecting")
    r = _post(c, "/whatsapp/desconectar", follow_redirects=False)
    assert r.status_code == 303 and "/whatsapp" in r.headers["location"]
    assert chamado["logout"] == 1 and chamado["conectar"] == 1
    assert evo._qr_cache, "desconectar deve cachear o QR retornado pelo connect"


def test_desconectar_whatsapp_cacheia_qr_em_connecting(monkeypatch):
    """P0: desconectar nao pode deixar connecting sem QR no cache do painel."""
    from fastapi.testclient import TestClient

    import painel
    from barbearia import evolution as evo

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    evo._qr_cache.clear()
    chamados = {"connect": 0}

    monkeypatch.setattr(evo, "logout", lambda instance=None: evo._limpar_qr_cache(instance))

    def _conectar(instance=None):
        chamados["connect"] += 1
        return {"base64": "data:image/png;base64,QUFBQQ=="}

    monkeypatch.setattr(evo, "conectar", _conectar)
    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "connecting")

    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(c, "/whatsapp/desconectar", follow_redirects=False)
    assert r.status_code == 303
    assert chamados["connect"] == 1
    b64, idade = evo.obter_qr_base64("barbearia")  # sem forcar
    assert b64 and idade is not None and idade >= 0
    assert chamados["connect"] == 1  # reusa cache; nao thrash
    st = evo.status_para_painel("barbearia")
    assert st.get("temQr") is True and st.get("estado") == "connecting"
    monkeypatch.setattr(
        evo, "qr_png_bytes",
        lambda instance=None: __import__("base64").b64decode("QUFBQQ=="),
    )
    pagina = c.get("/whatsapp")
    assert pagina.status_code == 200 and "Escaneie o QR" in pagina.text
    assert "Aguardando o QR" not in pagina.text


def test_evolution_extrair_mensagem():
    from barbearia import evolution as evo

    assert evo.extrair_telefone("5511999999999@s.whatsapp.net") == "5511999999999"
    assert evo.extrair_telefone("120363@g.us") is None
    assert evo.extrair_texto_mensagem({"conversation": " oi "}) == "oi"
    assert "áudio" in (evo.extrair_texto_mensagem({"audioMessage": {}}, "audioMessage") or "")


# ---------------- multi-salão ----------------
def _banco_legado(caminho):
    """Esquema de antes do multi-salão (produção atual), com dados."""
    import sqlite3
    con = sqlite3.connect(caminho)
    con.executescript("""
    CREATE TABLE clientes (telefone TEXT PRIMARY KEY, nome TEXT, barbeiro_preferido TEXT, observacoes TEXT,
        aceita_mensagens INTEGER NOT NULL DEFAULT 1, criado_em TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE agendamentos (id INTEGER PRIMARY KEY AUTOINCREMENT, telefone TEXT NOT NULL, nome_cliente TEXT,
        barbeiro TEXT NOT NULL, servico TEXT NOT NULL, preco REAL, inicio TEXT NOT NULL, fim TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'confirmado', lembrete_vespera INTEGER NOT NULL DEFAULT 0,
        lembrete_proximo INTEGER NOT NULL DEFAULT 0, pedido_avaliacao INTEGER NOT NULL DEFAULT 0,
        nota INTEGER, comentario TEXT, criado_em TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE INDEX idx_ag_barbeiro_inicio ON agendamentos (barbeiro, inicio);
    CREATE TABLE conversas (telefone TEXT PRIMARY KEY, historico TEXT NOT NULL DEFAULT '[]',
        atualizado_em REAL NOT NULL, humano_ate REAL NOT NULL DEFAULT 0, avisos TEXT NOT NULL DEFAULT '[]',
        followup_em REAL NOT NULL DEFAULT 0);
    CREATE TABLE lista_espera (id INTEGER PRIMARY KEY AUTOINCREMENT, telefone TEXT NOT NULL, data TEXT NOT NULL,
        servico TEXT NOT NULL, barbeiro TEXT, avisado INTEGER NOT NULL DEFAULT 0,
        criado_em TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE bloqueios (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL, barbeiro TEXT, motivo TEXT);
    CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT NOT NULL);
    """)
    con.execute("INSERT INTO clientes (telefone, nome, aceita_mensagens) VALUES (?, 'Ana', 0)", (TEL,))
    con.execute("""INSERT INTO agendamentos (telefone, nome_cliente, barbeiro, servico, preco, inicio, fim)
                   VALUES (?, 'Ana', 'Rafael', 'Corte', 35, '2026-11-21 09:00', '2026-11-21 09:30')""", (TEL,))
    con.execute("""INSERT INTO conversas (telefone, historico, atualizado_em, followup_em)
                   VALUES (?, '[{"role": "user", "parts": [{"text": "oi"}]}]', 123.0, 7.0)""", (TEL,))
    con.execute("INSERT INTO lista_espera (telefone, data, servico) VALUES (?, '2026-11-21', 'Corte')", (TEL,))
    con.execute("INSERT INTO bloqueios (data, motivo) VALUES (?, 'Feriado')", (QUARTA,))
    con.execute("INSERT INTO configuracoes (chave, valor) VALUES ('nome_salao', 'Navalha Antiga')")
    con.execute("""INSERT INTO configuracoes (chave, valor)
                   VALUES ('sem_bot', '[{"telefone": "5575988887777", "nome": "Mae"}]')""")
    con.commit()
    con.close()


def test_banco_de_producao_vira_salao_1(tmp_path, monkeypatch):
    import sqlite3

    from barbearia import contas, tenancy
    caminho = tmp_path / "prod.db"
    _banco_legado(caminho)
    monkeypatch.setattr(db, "CAMINHO_BANCO", str(caminho))
    db.criar_tabelas()
    db.criar_tabelas()  # idempotente

    assert (tmp_path / "prod.db.pre-multisalao.bak").exists()
    con = sqlite3.connect(caminho)
    pk = {r[1]: r[5] for r in con.execute("PRAGMA table_info(clientes)")}
    assert pk["salao_id"] and pk["telefone"]  # PK composta
    for tabela in ("clientes", "agendamentos", "conversas", "lista_espera", "bloqueios", "configuracoes"):
        assert con.execute(f"SELECT COUNT(*) FROM {tabela} WHERE salao_id != 1").fetchone()[0] == 0
        assert con.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0] >= 1
    assert not [r for r in con.execute("SELECT name FROM sqlite_master WHERE name LIKE '%__old'")]
    con.close()

    tenancy.definir_salao(1)
    assert db.nome_salao() == "Navalha Antiga"
    assert db.obter_cliente(TEL)["nome"] == "Ana" and not db.aceita_mensagens(TEL)
    assert db.carregar_conversa(TEL)[0][0]["parts"][0]["text"] == "oi"
    assert db.eh_sem_bot("75988887777")
    assert len(agenda.agenda_do_dia(agenda.ler_data(SABADO))) == 1
    assert agenda.horarios_livres(QUARTA, "Corte")["fechado"]
    assert contas.obter_salao(1)["ativo"] == 1
    assert contas.autenticar("dono", "s3nha")["salao_id"] == 1
    assert contas.autenticar("admin", "admin123")["papel"] == "admin"

    # salão novo começa vazio + follow-up de conversa parada desligado
    from barbearia import autonomia
    tenancy.definir_salao(contas.criar_salao("outro", "Outro Salão"))
    assert db.obter_cliente(TEL) is None and db.carregar_conversa(TEL)[0] == []
    assert not db.eh_sem_bot("75988887777") and db.nome_salao() == "Outro Salão"
    assert agenda.agenda_do_dia(agenda.ler_data(SABADO)) == []
    assert db.listar_servicos() == {} and db.listar_barbeiros() == {}  # sem dados de exemplo
    db.salvar_servicos({"Corte": (40.0, 30)})
    db.salvar_barbeiros([{"nome": "Rafael", "folgas": []}])
    assert not agenda.horarios_livres(QUARTA, "Corte").get("fechado")
    assert autonomia.followup().get("modo") == "off"
    assert autonomia.retencao().get("modo") == "off"
    assert autonomia.fila().get("avisar_espera") is False


def test_dois_saloes_nao_misturam_dados():
    from barbearia import contas, tenancy
    agenda.agendar(TEL, "Cliente A", SABADO, "09:00", "Corte", "Rafael")
    db.salvar_cliente(TEL, nome="Cliente A")
    db.salvar_conversa(TEL, [{"role": "user", "parts": [{"text": "salão 1"}]}], 100.0)
    db.salvar_servicos({"Corte VIP": (80.0, 60)})
    db.adicionar_sem_bot("75911110000", "Amigo")

    sid2 = contas.criar_salao("outra", "Outra Barbearia", "Rua 2", "5575900001111")
    tenancy.definir_salao(sid2)
    assert db.endereco() == "Rua 2" and db.telefone_dono_cadastrado() == "5575900001111"
    assert agenda.agenda_do_dia(agenda.ler_data(SABADO)) == []
    assert db.obter_cliente(TEL) is None and db.carregar_conversa(TEL)[0] == []
    assert "Corte VIP" not in db.listar_servicos() and not db.eh_sem_bot("75911110000")
    db.salvar_servicos({"Corte": (40.0, 30)})
    db.salvar_barbeiros([{"nome": "Rafael", "folgas": []}])
    agenda.agendar(TEL, "Cliente B", SABADO, "09:00", "Corte", "Rafael")  # mesmo horário, outro salão
    db.salvar_conversa(TEL, [{"role": "user", "parts": [{"text": "salão 2"}]}], 200.0)
    with pytest.raises(agenda.ErroAgenda):  # não cancela agendamento de outro salão pelo id
        agenda.cancelar(TEL, 1)

    tenancy.definir_salao(1)
    dia = agenda.agenda_do_dia(agenda.ler_data(SABADO))
    assert len(dia) == 1 and dia[0]["nome_cliente"] == "Cliente A"
    assert db.carregar_conversa(TEL)[0][0]["parts"][0]["text"] == "salão 1"
    assert list(db.listar_servicos()) == ["Corte VIP"]
    assert [c["telefone"] for c in db.conversas_esquecidas(100.0 + 3 * 3600)] == [TEL]
    resumo = contas.resumo_salao(sid2)
    assert resumo["nome"] == "Outra Barbearia" and resumo["servicos"] == 1  # só o que o salão cadastrou


def test_bot_usa_salao_do_ambiente(monkeypatch):
    import threading

    from barbearia import tenancy
    tenancy.limpar_salao()
    assert tenancy.usar_salao_do_ambiente() == 1  # instalação antiga sem SALAO_ID
    tenancy.limpar_salao()
    monkeypatch.setenv("SALAO_ID", "3")
    assert tenancy.usar_salao_do_ambiente() == 3
    visto = []
    t = threading.Thread(target=lambda: visto.append(tenancy.salao_id()))
    t.start()
    t.join()
    assert visto == [3]  # threads do bot (pool/lembretes) enxergam o mesmo salão


def test_painel_admin_e_donos_separados(monkeypatch):
    from fastapi.testclient import TestClient

    import painel
    from barbearia import contas
    from barbearia import evolution as evo
    monkeypatch.setattr(
        evo, "status_para_painel",
        lambda instance=None: {"conectado": False, "temQr": True, "instance": instance or "x"},
    )
    monkeypatch.setattr(evo, "qr_png_bytes", lambda instance=None: b"\x89PNG\r\n\x1a\nfake")
    monkeypatch.setattr(evo, "numero_conectado", lambda instance=None: None)
    monkeypatch.setattr(evo, "reiniciar_qr", lambda instance=None: {})
    monkeypatch.setattr(evo, "logout", lambda instance=None: None)
    monkeypatch.setattr(evo, "conectar", lambda instance=None: {})
    agenda.agendar(TEL, "Cliente do Um", SABADO, "09:00", "Corte", "Rafael")

    admin = TestClient(painel.app)
    r = admin.post("/login", data={"username": "admin", "senha": "admin123", "next": "/"},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    assert admin.get("/", follow_redirects=False).headers["location"] == "/admin"  # admin não vê agenda de dono
    admin_html = admin.get("/admin").text
    assert "Salões" in admin_html and "Trocar usuário / senha" in admin_html
    r = _post(admin, "/admin/saloes/criar", data={
        "slug": "centro", "nome": "Barbearia Centro",
        "dono_username": "dono2", "dono_senha": "senha22",
    }, follow_redirects=False)
    assert r.status_code == 303 and "ok=criado" in r.headers["location"]
    r = _post(admin, "/admin/saloes/criar", data={"slug": "centro", "nome": "Repetido"}, follow_redirects=False)
    assert "erro=" in r.headers["location"]
    assert "dono2" in admin.get("/admin/usuarios").text and "Barbearia Centro" in admin.get("/admin").text
    assert "Trocar usuário / senha" in admin.get("/admin").text and "dono2" in admin.get("/admin").text
    assert contas.autenticar("dono2", "senha22")["salao_id"] == 2

    # admin troca usuário e senha num passo
    r = _post(admin,
        "/admin/usuarios/dono2/salvar",
        data={"novo_username": "dono-centro", "senha": "ab12"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "dono-centro" in r.headers["location"] and "ok=salvo" in r.headers["location"]
    assert contas.instance_evolution(2).startswith("salao-2-")

    dono2 = TestClient(painel.app)
    r = _post(dono2,
        "/login",
        data={"username": "dono-centro", "senha": "ab12", "next": "/"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/"
    r = dono2.get(f"/?data={SABADO}")
    assert "Barbearia Centro" in r.text and "Cliente do Um" not in r.text
    assert dono2.get("/admin").status_code == 403
    # chave Gemini só no Perfil do dono
    perfil = dono2.get("/salao")
    assert perfil.status_code == 200 and "Perfil" in perfil.text and "Chave Gemini" in perfil.text
    r = _post(dono2,
        "/salao",
        data={
            "nome": "Barbearia Centro",
            "endereco": "Rua A, 1",
            "telefone_dono": "5575999990000",
            "gemini_api_key": "AIzaSyDonoCentro999",
            "manter_gemini": "1",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and contas.gemini_api_key(2) == "AIzaSyDonoCentro999"
    # cada salão tem WhatsApp próprio (instância Evolution separada)
    wa2 = dono2.get("/whatsapp")
    assert wa2.status_code == 200 and "Escaneie o QR" in wa2.text
    assert contas.instance_evolution(2) in wa2.text
    assert "Perfil" in wa2.text  # aviso aponta para o perfil
    assert dono2.get("/whatsapp/qr.png").status_code == 200
    assert _post(dono2, "/whatsapp/desconectar", follow_redirects=False).status_code == 303

    dono1 = TestClient(painel.app)
    r = dono1.post("/login", data={"username": "", "senha": "s3nha", "next": "/"}, follow_redirects=False)
    assert r.status_code == 303
    assert "Cliente do Um" in dono1.get(f"/?data={SABADO}").text
    assert "Escaneie o QR" in dono1.get("/whatsapp").text

    # desativar o dono derruba a sessão dele na hora
    r = _post(admin,
        "/admin/usuarios/desativar",
        data={"username": "dono-centro"},
        follow_redirects=False,
    )
    assert "ok=desativado" in r.headers["location"]
    assert "/login" in dono2.get("/", follow_redirects=False).headers["location"]
    assert dono2.post("/login", data={"username": "dono-centro", "senha": "ab12"}).status_code == 200

    # cookie adulterado (troca de salão) não vale
    token = dono1.cookies.get(painel.COOKIE_SESSAO)
    falso = token.replace("|dono|1|", "|dono|2|")
    intruso = TestClient(painel.app, cookies={painel.COOKIE_SESSAO: falso})
    assert "/login" in intruso.get("/", follow_redirects=False).headers["location"]


def test_barbeiro_marca_no_painel(monkeypatch):
    """Dono cria acesso; barbeiro entra e marca no próprio nome (mesmo se mandar outro)."""
    from fastapi.testclient import TestClient

    import painel
    from barbearia import contas

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    dono = TestClient(painel.app)
    _login_painel(dono)
    assert "Marcar horário" in dono.get("/").text
    assert "Acesso ao painel (barbeiro)" in dono.get("/profissionais").text

    r = _post(dono,
        "/profissionais/acesso",
        data={"barbeiro_nome": "Rafael", "username": "rafael", "senha": "rafa12"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "ok=acesso" in r.headers["location"]
    assert contas.autenticar("rafael", "rafa12")["papel"] == "barbeiro"
    assert contas.acesso_barbeiro(1, "Rafael")["username"] == "rafael"

    barb = TestClient(painel.app)
    r = _post(barb,
        "/login",
        data={"username": "rafael", "senha": "rafa12", "next": "/"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/"
    home = barb.get(f"/?data={SABADO}")
    assert home.status_code == 200
    assert "Marcar horário" in home.text
    assert "Rafael" in home.text
    assert 'aria-label="Menu do barbeiro"' in home.text
    assert 'href="/estoque"' not in home.text
    assert barb.get("/estoque", follow_redirects=False).status_code == 403
    assert barb.get("/profissionais", follow_redirects=False).status_code == 403

    # tenta marcar como Diego, mas o servidor força Rafael
    r = _post(barb,
        "/agendar",
        data={
            "data": SABADO,
            "hora": "14:00",
            "servico": "Corte",
            "barbeiro": "Diego",
            "nome_cliente": "Cliente do Rafael",
            "telefone": "5575999888777",
            "voltar_data": SABADO,
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and "ok=marcado" in r.headers["location"]
    itens = agenda.agenda_do_dia(agenda.ler_data(SABADO))
    marcado = [i for i in itens if i["nome_cliente"] == "Cliente do Rafael"]
    assert len(marcado) == 1 and marcado[0]["barbeiro"] == "Rafael"

    # folga só no próprio nome — colocar e tirar
    folgas = barb.get("/bloqueios")
    assert folgas.status_code == 200 and "Bloquear ou liberar" in folgas.text
    assert "Meu almoço" in folgas.text
    assert "Dia inteiro" in folgas.text and "Só um horário" in folgas.text
    r = _post(barb,
        "/bloquear",
        data={"data": QUARTA, "barbeiro": "", "motivo": "passeio", "tipo": "dia"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    with db.conexao() as con:
        row = con.execute(
            "SELECT id, barbeiro FROM bloqueios WHERE salao_id = 1 AND data = ?",
            (QUARTA,),
        ).fetchone()
    assert row and row["barbeiro"] == "Rafael"
    # ausência só por horário
    r = _post(barb,
        "/bloquear",
        data={
            "data": SABADO, "barbeiro": "Rafael", "motivo": "dentista",
            "tipo": "faixa", "hora_inicio": "15:00", "hora_fim": "16:00",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "15:00" not in agenda.horarios_livres(SABADO, "Corte", "Rafael")["livres_por_barbeiro"]["Rafael"]
    # tirar o bloqueio do dia (folga)
    r = _post(barb,
        "/desbloquear",
        data={"bloqueio_id": str(row["id"]), "data": QUARTA, "barbeiro": "Rafael"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    with db.conexao() as con:
        ainda = con.execute(
            "SELECT id FROM bloqueios WHERE salao_id = 1 AND id = ?", (row["id"],),
        ).fetchone()
    assert ainda is None

    # não cancela horário de outro profissional (POST + UI sem ações)
    outro = agenda.agendar(TEL, "Cliente do Diego", SABADO, "16:00", "Corte", "Diego")
    r = _post(barb, "/cancelar", data={"id": str(outro["id"]), "data": SABADO},
              follow_redirects=False)
    assert r.status_code == 403
    assert agenda.obter_agendamento(outro["id"])["status"] == "confirmado"
    home2 = barb.get(f"/?data={SABADO}").text
    assert "Cliente do Diego" in home2  # vê a agenda
    assert f"name=id value={outro['id']}" not in home2  # sem botões no card alheio
    assert f"name=id value={marcado[0]['id']}" in home2  # age no próprio
    assert "Meu resultado" in home2
    assert TEL not in home2  # telefone do Diego mascarado
    assert "••••" in home2


def test_whatsapp_connecting_sem_qr_orienta_gerar(monkeypatch):
    """Connecting sem cache não pode mentir 'Evolution gerando' em loop."""
    from fastapi.testclient import TestClient

    import painel
    from barbearia import evolution as evo

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    evo._qr_cache.clear()
    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "connecting")
    monkeypatch.setattr(evo, "conectar", lambda instance=None: (_ for _ in ()).throw(AssertionError("não connect")))
    monkeypatch.setattr(
        evo, "status_para_painel",
        lambda instance=None: {"conectado": False, "temQr": False, "estado": "connecting"},
    )
    c = TestClient(painel.app)
    _login_painel(c)
    r = c.get("/whatsapp")
    assert r.status_code == 200
    assert "Gerar QR novo" in r.text
    assert "connecting" in r.text.lower()
    assert "Aguardando o QR… a Evolution ainda está gerando." not in r.text


def test_painel_senha_env_nao_sobrescreve_hash(monkeypatch):
    """Depois que o admin troca a senha do dono, PAINEL_SENHA do .env deixa de abrir."""
    from fastapi.testclient import TestClient

    import painel
    from barbearia import contas

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    monkeypatch.setenv("ADMIN_SENHA", "admin123")
    contas.garantir_plataforma()
    contas.alterar_senha("dono", "nova99")
    assert contas.autenticar("dono", "nova99")
    assert contas.autenticar("dono", "s3nha") is None
    c = TestClient(painel.app)
    c.get("/login")
    r = c.post("/login", data={"username": "dono", "senha": "s3nha", "next": "/"},
               follow_redirects=False)
    assert r.status_code == 200 and "Senha incorreta" in r.text
    r = c.post("/login", data={"username": "dono", "senha": "nova99", "next": "/"},
               follow_redirects=False)
    assert r.status_code == 303


def test_almoco_personalizado_e_bloqueio_faixa():
    """Almoço do barbeiro e ausência por horário tiram a vaga; IA só vê livres reais."""
    # almoço personalizado 13:00–14:00 no Rafael (em vez do 12:00–13:00 do salão)
    db.salvar_almoco_barbeiro("Rafael", almoco={"inicio": "13:00", "fim": "14:00"})
    livres = agenda.horarios_livres(SABADO, "Corte", "Rafael")["livres_por_barbeiro"]["Rafael"]
    assert "12:00" in livres and "12:30" in livres
    assert "13:00" not in livres and "13:30" not in livres

    # ausência 15:00–16:00: ninguém marca
    agenda.bloquear(SABADO, "Rafael", "dentista", hora_inicio="15:00", hora_fim="16:00")
    livres2 = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    assert "15:00" not in livres2["livres_por_barbeiro"]["Rafael"]
    assert "15:30" not in livres2["livres_por_barbeiro"]["Rafael"]
    assert "14:30" in livres2["livres_por_barbeiro"]["Rafael"]
    assert livres2["bloqueios_por_barbeiro"]["Rafael"]["ausencias"]
    with pytest.raises(agenda.ErroAgenda) as exc:
        agenda.agendar(TEL, "Ana", SABADO, "15:00", "Corte", "Rafael")
    assert "dentista" in str(exc.value).lower() or "15:00" in str(exc.value)

    # horário ocupado → mensagem clara; sem inventar
    agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    chk = agenda.checar_horario_pedido(SABADO, "10:00", "Corte", "Rafael")
    assert chk["livre"] is False and "NÃO está livre" in chk["mensagem"]

    # dia de folga do barbeiro: mensagem explícita (sem inventar vaga)
    agenda.bloquear(SABADO, "Rafael", "folga total")
    vazio = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    assert "folga" in (vazio.get("mensagem") or "").lower()
    assert "livres_por_barbeiro" not in vazio or not vazio.get("livres_por_barbeiro")


def test_almoco_salao_por_dia_e_desbloqueio_faixa():
    db.salvar_almoco_salao(
        modo="por_dia",
        fixo={"inicio": "12:00", "fim": "13:00"},
        por_dia={"5": {"inicio": "11:30", "fim": "12:30"}},  # sábado
    )
    livres = agenda.horarios_livres(SABADO, "Corte", "Rafael")["livres_por_barbeiro"]["Rafael"]
    assert "11:30" not in livres and "12:00" not in livres
    assert "12:30" in livres  # almoço até 12:30

    agenda.bloquear(SABADO, "Rafael", "saída", hora_inicio="09:00", hora_fim="10:00")
    assert "09:00" not in agenda.horarios_livres(SABADO, "Corte", "Rafael")["livres_por_barbeiro"]["Rafael"]
    n = agenda.desbloquear(SABADO, "Rafael", hora_inicio="09:00", hora_fim="10:00")
    assert n >= 1
    assert "09:00" in agenda.horarios_livres(SABADO, "Corte", "Rafael")["livres_por_barbeiro"]["Rafael"]


def test_evolution_qr_cache_reusa_mesmo_codigo(monkeypatch):
    """Painel não deve pedir QR novo a cada reload — reusa só até o TTL curto."""
    from barbearia import evolution as evo

    evo._qr_cache.clear()
    chamados = {"n": 0}

    def _fake_conectar(instance=None):
        chamados["n"] += 1
        return {"base64": f"data:image/png;base64,QUSE{chamados['n']}"}

    monkeypatch.setattr(evo, "conectar", _fake_conectar)
    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "close")
    b1, idade1 = evo.obter_qr_base64("salao-teste")
    b2, idade2 = evo.obter_qr_base64("salao-teste")
    assert chamados["n"] == 1
    assert b1 == b2 and idade1 == 0 and idade2 is not None and idade2 >= 0

    b3, idade3 = evo.obter_qr_base64("salao-teste", forcar=True)
    assert chamados["n"] == 2 and b3 != b1 and idade3 == 0

    # depois do TTL (~20s) pede QR novo — senão o WhatsApp recusa o código velho
    evo._qr_cache["salao-teste"]["ts"] = __import__("time").time() - (evo._QR_TTL_SEG + 1)
    b4, idade4 = evo.obter_qr_base64("salao-teste")
    assert chamados["n"] == 3 and b4 != b3 and idade4 == 0


def test_reiniciar_qr_apaga_instancia_presa(monkeypatch):
    """Gerar QR novo limpa sessão 401/connecting e recria a instância."""
    from barbearia import evolution as evo

    evo._qr_cache.clear()
    passos: list[str] = []

    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "connecting")
    monkeypatch.setattr(evo, "logout", lambda instance=None: passos.append("logout"))
    monkeypatch.setattr(evo, "apagar_instancia", lambda instance=None: passos.append("delete"))
    monkeypatch.setattr(evo, "garantir_instancia", lambda instance=None: passos.append("create"))
    monkeypatch.setattr(
        evo, "conectar",
        lambda instance=None: (passos.append("connect") or {"base64": "data:image/png;base64,QQ=="}),
    )
    data = evo.reiniciar_qr("salao-teste")
    assert passos == ["logout", "delete", "create", "connect"]
    assert data.get("base64")
    assert evo._qr_cache["salao-teste"]["b64"]


def test_qr_painel_povoa_cache_em_connecting_sem_qr(monkeypatch, tmp_path):
    """Sem QR no volume: painel/bot pedem connect uma vez e gravam cache compartilhado."""
    import time

    from barbearia import db as dbmod
    from barbearia import evolution as evo

    evo._qr_cache.clear()
    evo._connecting_desde.clear()
    monkeypatch.setattr(dbmod, "CAMINHO_BANCO", str(tmp_path / "x.db"))
    chamados = {"n": 0}

    def _fake_conectar(instance=None):
        chamados["n"] += 1
        return {"base64": f"data:image/png;base64,QUE{chamados['n']}"}

    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "connecting")
    monkeypatch.setattr(evo, "conectar", _fake_conectar)
    b64, idade = evo.obter_qr_base64("salao-teste")
    assert b64.startswith("data:image") and idade == 0 and chamados["n"] == 1
    # segunda leitura reusa cache (memória/disco), sem novo connect
    evo._qr_cache.clear()  # simula outro container; disco ainda tem
    b2, _ = evo.obter_qr_base64("salao-teste")
    assert b2 == b64 and chamados["n"] == 1
    st = evo.status_para_painel("salao-teste")
    assert st.get("temQr") is True and st.get("estado") == "connecting"

    # QR vencido em connecting NÃO pode ser reusado (WhatsApp recusa o código)
    evo._qr_cache["salao-teste"]["ts"] = time.time() - (evo._QR_TTL_SEG + 2)
    evo._gravar_qr_disco(
        "salao-teste", b64, time.time() - (evo._QR_TTL_SEG + 2),
    )
    b3, idade3 = evo.obter_qr_base64("salao-teste")
    assert chamados["n"] == 2 and b3 != b64 and idade3 == 0


def test_webhook_exige_apikey_e_ignora_eco_fromme(monkeypatch):
    """Webhook do bot exige apikey; eco fromMe do sendText não pausa a IA."""
    from starlette.requests import Request

    import bot_whatsapp
    from barbearia import evolution as evo

    monkeypatch.setattr(evo, "WEBHOOK_SECRET", "chave-teste-webhook")

    def _req(query: str = "", headers: list | None = None) -> Request:
        return Request({
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "path": "/webhook",
            "raw_path": b"/webhook",
            "root_path": "",
            "scheme": "http",
            "query_string": query.encode(),
            "headers": headers or [],
            "client": ("127.0.0.1", 123),
            "server": ("test", 80),
        })

    assert bot_whatsapp._webhook_autorizado(_req()) is False
    assert bot_whatsapp._webhook_autorizado(_req("apikey=chave-teste-webhook")) is True
    assert bot_whatsapp._webhook_autorizado(
        _req(headers=[(b"apikey", b"chave-teste-webhook")]),
    ) is True

    monkeypatch.setattr(evo, "WEBHOOK_SECRET", "")
    assert bot_whatsapp._webhook_autorizado(_req("apikey=qualquer")) is False

    assert bot_whatsapp._fromme_marcacao_dono("sim", "dono") is False
    assert bot_whatsapp._fromme_marcacao_dono("14h", "dono") is False
    assert bot_whatsapp._fromme_marcacao_dono("#agenda", "dono") is True

    evo.registrar_envio(TEL, "Oi! Quer marcar um horário?")
    assert evo.eh_eco_envio(TEL, "Oi! Quer marcar um horário?")
    assert not evo.eh_eco_envio(TEL, "mensagem do dono diferente")


def test_admin_definir_salao_none_nao_herda_env(monkeypatch):
    """definir_salao(None) no painel admin não pode cair no SALAO_ID do processo."""
    from barbearia import db, tenancy

    monkeypatch.setenv("SALAO_ID", "1")
    tenancy.definir_salao(1)
    db.salvar_config("nome_salao", "Antes")
    tenancy.definir_salao(None)
    assert tenancy.salao_id(obrigatorio=False) is None
    with pytest.raises(tenancy.SemSalao):
        tenancy.salao_id(obrigatorio=True)
    with pytest.raises(tenancy.SemSalao):
        db.salvar_config("nome_salao", "AlteradoViaAdmin")
    tenancy.definir_salao(1)
    assert db.nome_salao() == "Antes"


def test_instance_evolution_nao_pode_colidir():
    from barbearia import contas
    sid2 = contas.criar_salao("loja-inst", "Loja Inst", "Rua Y", "5575990002222")
    with pytest.raises(ValueError, match="já está"):
        contas._assert_instance_livre(contas.instance_evolution(1), sid2)


def test_webhook_sem_instance_nao_cai_no_salao_1_com_multi():
    """P0 tenancy: com 2+ salões, payload sem instance não processa no salão 1."""
    import bot_whatsapp
    from barbearia import contas

    sid2 = contas.criar_salao("centro-wh", "Centro WH", "Rua Z", "5575990003333")
    assert sid2 != 1
    assert len(contas.listar_saloes(apenas_ativos=True)) >= 2

    visto = []

    class _Pool:
        def submit(self, fn, *a, **k):
            visto.append(a)

    bot_whatsapp._pool = _Pool()
    bot_whatsapp._vistos.clear()

    payload = {
        "event": "messages.upsert",
        # sem instance / instanceName
        "data": {
            "key": {
                "remoteJid": f"{TEL}@s.whatsapp.net",
                "fromMe": False,
                "id": "SEM-INST-1",
            },
            "message": {"conversation": "oi sem instance"},
            "messageType": "conversation",
        },
    }
    bot_whatsapp.tratar_mensagem(payload)
    assert visto == []
    assert bot_whatsapp._instance_do_webhook(payload) is None

    # com instance do salão 2, roteia certo
    payload["instance"] = contas.instance_evolution(sid2)
    payload["data"]["key"]["id"] = "COM-INST-2"
    bot_whatsapp.tratar_mensagem(payload)
    assert len(visto) == 1 and visto[0][2] == sid2


def test_webhook_legado_um_salao_aceita_fallback_instance(monkeypatch):
    """Instalação antiga (1 salão): sem instance no payload ainda usa EVOLUTION_INSTANCE."""
    import bot_whatsapp
    from barbearia import contas
    from barbearia import evolution as evo

    monkeypatch.setattr(evo, "INSTANCE", "barbearia")
    assert [s["id"] for s in contas.listar_saloes(apenas_ativos=True)] == [1]
    assert bot_whatsapp._instance_do_webhook({"event": "messages.upsert"}) == "barbearia"


def test_assert_instance_livre_bloqueia_salao_inativo():
    from barbearia import contas

    sid2 = contas.criar_salao("velha-inst", "Velha", "Rua W", "5575990004444")
    nome = contas.instance_evolution(sid2)
    contas.desativar_salao(sid2)
    sid3 = contas.criar_salao("nova-inst", "Nova", "Rua V", "5575990005555")
    with pytest.raises(ValueError, match="inativo"):
        contas._assert_instance_livre(nome, sid3)


def test_fila_connecting_enfileira_sem_send_e_nao_reinicia_connect(monkeypatch):
    """estado=connecting com QR: enfileira; garantir_conexao não invalida o QR."""
    from barbearia import evolution as evo
    from barbearia import operacao
    from barbearia.evolution import ErroEnvio

    evo._qr_cache.clear()
    evo._connecting_desde.clear()
    evo._cache_qr_set("barbearia", "data:image/png;base64,QQ==")
    evo.marcar_connecting("barbearia")
    chamados = {"send": 0, "connect": 0, "reset": 0}

    monkeypatch.setattr(operacao.evo, "estado_conexao", lambda instance=None: "connecting")
    monkeypatch.setattr(operacao.evo, "connecting_travado", lambda instance=None, **k: False)
    monkeypatch.setattr(
        operacao.evo, "conectar",
        lambda instance=None: chamados.__setitem__("connect", chamados["connect"] + 1) or {},
    )
    monkeypatch.setattr(
        operacao.evo, "reiniciar_qr",
        lambda instance=None: chamados.__setitem__("reset", chamados["reset"] + 1) or {},
    )

    def boom(*a, **k):
        chamados["send"] += 1
        raise ErroEnvio("should not run")

    monkeypatch.setattr(operacao.evo, "enviar_texto", boom)

    ok = operacao.enviar_ou_enfileirar(TEL, "Oi, fila connecting", instance="barbearia", salao_id=1)
    assert ok is False
    assert chamados["send"] == 0
    assert db.contar_fila_envio(1) == 1
    assert operacao.garantir_conexao("barbearia") == "connecting"
    assert chamados["connect"] == 0 and chamados["reset"] == 0
    assert operacao.drenar_fila(1, "barbearia") == 0


def test_drenar_flap_nao_queima_tentativa(monkeypatch):
    """Erro de conexão na drenagem adia sem incrementar tentativas."""
    import time as _time

    from barbearia import operacao
    from barbearia.evolution import ErroEnvio

    eid = db.enfileirar_envio(TEL, "reenvio flap", instance="barbearia", erro="x", delay_seg=0)
    with db.conexao() as con:
        con.execute("UPDATE fila_envio SET proximo_em = 0, tentativas = 0 WHERE id = ?", (eid,))

    monkeypatch.setattr(operacao, "garantir_conexao", lambda instance: "open")

    def falha(*a, **k):
        raise ErroEnvio("Connection Closed 1006")

    monkeypatch.setattr(operacao.evo, "enviar_texto", falha)
    assert operacao.drenar_fila(1, "barbearia") == 0
    pend = db.pendentes_envio(agora=_time.time() + 999)
    assert pend and int(pend[0]["tentativas"]) == 0
    assert db.contar_fila_envio(1) == 1


def test_health_nao_enumera_saloes_nem_instances(monkeypatch):
    """ /health redigido: sem lista de salão/instance (evita enumeração). """
    import bot_whatsapp
    from barbearia import evolution as evo

    monkeypatch.setattr(
        bot_whatsapp.contas, "listar_saloes",
        lambda apenas_ativos=True: [{"id": 1, "nome": "X"}],
    )
    monkeypatch.setattr(bot_whatsapp.contas, "instance_evolution", lambda sid: "segredo-inst")
    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "connecting")
    monkeypatch.setattr(db, "contar_fila_envio", lambda salao_id=None: 3)
    monkeypatch.setattr(evo, "WEBHOOK_SECRET", "x")

    body = bot_whatsapp.health()
    assert set(body) <= {"ok", "saloes_ativos", "com_alerta", "webhook_protegido"}
    blob = str(body)
    assert "segredo-inst" not in blob
    assert "salao_id" not in blob
    assert body["ok"] is False and body["com_alerta"] == 1


def test_reabre_programada_clube(monkeypatch):
    """Falha após claim da cobrança do clube deve reabrir o dia."""
    from barbearia import autonomia
    from barbearia.atendente import Atendente

    autonomia.salvar_clube({
        "ativo": True, "cobranca_modo": "automatico", "dias_antes_cobranca": 5,
        "estilo": "fixo", "modelo_cobranca": "Oi {nome} pague {valor}", "pix": "pix@x",
    })
    with db.conexao() as con:
        cur = con.execute(
            """INSERT INTO clube_planos (salao_id, nome, valor_mensal, ativo)
               VALUES (1, 'Mensal', 50, 1)"""
        )
        pid = int(cur.lastrowid)
        cur = con.execute(
            """INSERT INTO clube_membros
               (salao_id, telefone, nome, plano_id, valor, dia_cobranca, inicio,
                proximo_vencimento, ativo)
               VALUES (1, ?, 'Gui', ?, 50, 10, '2026-11-01', '2026-11-20', 1)""",
            (TEL, pid),
        )
        mid = int(cur.lastrowid)

    bot = Atendente(FakeIA([]), enviar=lambda t, x: (_ for _ in ()).throw(RuntimeError("down")))
    # claim manual + reopen path
    autonomia.marcar_cobranca_enviada(mid)
    with db.conexao() as con:
        row = dict(con.execute("SELECT ultima_cobranca_em FROM clube_membros WHERE id=?", (mid,)).fetchone())
    assert row["ultima_cobranca_em"]
    bot._reabrir_programada({"tipo": "clube", "id": mid})
    with db.conexao() as con:
        row2 = dict(con.execute("SELECT ultima_cobranca_em FROM clube_membros WHERE id=?", (mid,)).fetchone())
    assert row2["ultima_cobranca_em"] in (None, "")


def test_dono_admin_403_html_sem_salao(monkeypatch):
    """Dono em /admin recebe 403 HTML (não 500 por nav/clube sem salão)."""
    from fastapi.testclient import TestClient

    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    c = TestClient(painel.app, raise_server_exceptions=True)
    _login_painel(c)
    r = c.get("/admin")
    assert r.status_code == 403
    assert "Sem permissão" in r.text


def test_trocar_horarios_so_dono(monkeypatch):
    """Barbeiro não troca horários via POST mesmo conhecendo os IDs."""
    from fastapi.testclient import TestClient

    import painel
    from barbearia import contas

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    dono = TestClient(painel.app)
    _login_painel(dono)
    _post(dono, "/profissionais/acesso", data={
        "barbeiro_nome": "Rafael", "username": "rafael", "senha": "rafa12",
    })
    a = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    b = agenda.agendar("5575999000111", "Bia", SABADO, "11:00", "Corte", "Rafael")
    barb = TestClient(painel.app)
    barb.get("/login")
    assert _post(barb, "/login", data={
        "username": "rafael", "senha": "rafa12", "next": "/",
    }, follow_redirects=False).status_code == 303
    barb.get("/")
    r = _post(barb, "/agenda/trocar", data={
        "id_a": str(a["id"]), "id_b": str(b["id"]), "data": SABADO,
    }, follow_redirects=False)
    assert r.status_code == 403
    assert agenda.obter_agendamento(a["id"])["inicio"].endswith("10:00")
    assert agenda.obter_agendamento(b["id"])["inicio"].endswith("11:00")
    assert contas.autenticar("rafael", "rafa12")


def test_ics_barbeiro_so_propria_agenda(monkeypatch):
    """Barbeiro baixa .ics só com os próprios clientes."""
    from fastapi.testclient import TestClient

    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    dono = TestClient(painel.app)
    _login_painel(dono)
    _post(dono, "/profissionais/acesso", data={
        "barbeiro_nome": "Rafael", "username": "rafael", "senha": "rafa12",
    })
    agenda.agendar(TEL, "ClienteRafa", SABADO, "10:00", "Corte", "Rafael")
    agenda.agendar("5575999000222", "ClienteDiego", SABADO, "10:00", "Corte", "Diego")
    barb = TestClient(painel.app)
    barb.get("/login")
    _post(barb, "/login", data={"username": "rafael", "senha": "rafa12", "next": "/"},
          follow_redirects=False)
    ics = barb.get("/calendario/baixar.ics")
    assert ics.status_code == 200
    assert "ClienteRafa" in ics.text
    assert "ClienteDiego" not in ics.text
    assert "Diego" not in ics.text


def test_sessao_cai_ao_trocar_senha(monkeypatch):
    """Cookie antigo deixa de valer depois que a senha muda no banco."""
    from fastapi.testclient import TestClient

    import painel
    from barbearia import contas

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    c = TestClient(painel.app)
    _login_painel(c)
    assert c.get("/").status_code == 200
    contas.alterar_senha("dono", "nova88")
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303
    assert "/login" in (r.headers.get("location") or "")


def test_painel_secret_impede_forja_com_senha(monkeypatch, tmp_path):
    """Com PAINEL_SECRET, HMAC baseado em PAINEL_SENHA não autentica."""
    import hashlib
    import hmac
    import time

    from fastapi.testclient import TestClient

    import painel
    from barbearia import contas

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    monkeypatch.setenv("ADMIN_SENHA", "admin123")
    monkeypatch.setenv("PAINEL_SECRET", "segredo-dedicado-de-teste-xyz")
    contas.garantir_plataforma()
    h = contas.senha_hash_de("dono")
    fp = hashlib.sha256(h.encode()).hexdigest()[:16]
    dados = f"dono|dono|1|{int(time.time())}|{fp}"

    def _assina(mat: str) -> str:
        dig = hashlib.sha256(f"barbearia-painel|{mat}".encode()).digest()
        return hmac.new(dig, dados.encode(), hashlib.sha256).hexdigest()

    forjado_senha = f"{dados}.{_assina('s3nha|admin123')}"
    ok_secret = f"{dados}.{_assina('segredo-dedicado-de-teste-xyz')}"
    r_bad = TestClient(painel.app, cookies={painel.COOKIE_SESSAO: forjado_senha}).get(
        "/", follow_redirects=False,
    )
    r_ok = TestClient(painel.app, cookies={painel.COOKIE_SESSAO: ok_secret}).get(
        "/", follow_redirects=False,
    )
    assert r_bad.status_code == 303 and "/login" in (r_bad.headers.get("location") or "")
    assert r_ok.status_code == 200


def test_hmac_nao_usa_painel_senha_sem_secret(monkeypatch, tmp_path):
    """Sem PAINEL_SECRET o app usa arquivo local — senha do .env não assina cookie."""
    import hashlib
    import hmac
    import time

    from fastapi.testclient import TestClient

    import painel
    from barbearia import contas

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    monkeypatch.setenv("ADMIN_SENHA", "admin123")
    monkeypatch.delenv("PAINEL_SECRET", raising=False)
    # Garante que o arquivo de segredo nasce no tmp do teste (ao lado do DB).
    contas.garantir_plataforma()
    c = TestClient(painel.app)
    _login_painel(c)
    assert (tmp_path / ".painel_secret").is_file()
    h = contas.senha_hash_de("dono")
    fp = hashlib.sha256(h.encode()).hexdigest()[:16]
    dados = f"dono|dono|1|{int(time.time())}|{fp}"
    dig = hashlib.sha256(b"barbearia-painel|s3nha|admin123").digest()
    forjado = f"{dados}.{hmac.new(dig, dados.encode(), hashlib.sha256).hexdigest()}"
    r = TestClient(painel.app, cookies={painel.COOKIE_SESSAO: forjado}).get(
        "/", follow_redirects=False,
    )
    assert r.status_code == 303 and "/login" in (r.headers.get("location") or "")
    assert c.get("/").status_code == 200


def test_csrf_403_grava_cookie_e_origem(monkeypatch):
    """403 de CSRF já devolve cookie novo; Origin divergente também bloqueia."""
    from fastapi.testclient import TestClient

    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    c = TestClient(painel.app)
    _login_painel(c)
    r = c.post(
        "/salao",
        data={"nome": "Hack", "endereco": "x", "telefone_dono": "5575999990000"},
        follow_redirects=False,
    )
    assert r.status_code == 403
    assert "painel_csrf=" in (r.headers.get("set-cookie") or "")
    novo = c.cookies.get(painel.COOKIE_CSRF)
    assert novo
    r_ok = c.post(
        "/salao",
        data={
            "nome": "Ok CSRF refresh",
            "endereco": "Rua C, 3",
            "telefone_dono": "5575999990000",
            "csrf_token": novo,
        },
        follow_redirects=False,
    )
    assert r_ok.status_code == 303 and db.nome_salao() == "Ok CSRF refresh"

    r_origem = c.post(
        "/salao",
        data={
            "nome": "Evil",
            "endereco": "x",
            "telefone_dono": "5575999990000",
            "csrf_token": _csrf(c),
        },
        headers={"Origin": "https://evil.example"},
        follow_redirects=False,
    )
    assert r_origem.status_code == 403
    assert "origem" in r_origem.text.lower()


def test_remarcar_mesmo_horario_nao_conflita_consigo():
    """Remarcar para o próprio slot (ou sobreposição do próprio id) não falha."""
    marcado = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    # mesmo horário / mesma duração — sem except_ids isso bloqueava
    r = agenda.remarcar(TEL, marcado["id"], SABADO, "10:00", "Rafael")
    assert r["ok"] is True
    novo = agenda.obter_agendamento(r["novo"]["id"])
    assert novo["inicio"].endswith("10:00")


def test_garantir_webhook_nao_regrava_em_storm(monkeypatch):
    """Flap do celular: webhook ok + throttle → não chama /webhook/set em loop."""
    from barbearia import evolution as evo

    evo._webhook_ok_em.clear()
    sets = {"n": 0}

    monkeypatch.setattr(evo, "url_webhook", lambda: "http://bot:8000/webhook?apikey=x")
    monkeypatch.setattr(evo, "webhook_ativo", lambda instance=None: True)

    def set_boom(instance=None):
        sets["n"] += 1
        raise AssertionError("não deveria regravar")

    monkeypatch.setattr(evo, "configurar_webhook", set_boom)
    assert evo.garantir_webhook("barbearia") is True
    assert evo.garantir_webhook("barbearia") is True
    assert sets["n"] == 0


def test_connection_update_connecting_nao_forca_ciclo(monkeypatch):
    """Dono falando com outra pessoa: connecting não chama connect/ciclo_salao."""
    import bot_whatsapp
    from barbearia import evolution as evo

    chamados = {"ciclo": 0, "set": 0, "drena": 0, "garantir": 0}

    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "connecting")
    monkeypatch.setattr(
        evo, "garantir_webhook",
        lambda instance=None, **k: chamados.__setitem__("garantir", chamados["garantir"] + 1) or True,
    )
    monkeypatch.setattr(
        evo, "configurar_webhook",
        lambda instance=None: chamados.__setitem__("set", chamados["set"] + 1),
    )
    monkeypatch.setattr(
        bot_whatsapp.operacao, "ciclo_salao",
        lambda salao: chamados.__setitem__("ciclo", chamados["ciclo"] + 1) or {},
    )
    monkeypatch.setattr(
        bot_whatsapp.operacao, "drenar_fila",
        lambda sid, instance: chamados.__setitem__("drena", chamados["drena"] + 1) or 0,
    )

    bot_whatsapp.tratar_mensagem({
        "event": "connection.update",
        "instance": "barbearia",
        "data": {"state": "connecting"},
    })
    assert chamados["garantir"] == 1
    assert chamados["ciclo"] == 0 and chamados["drena"] == 0 and chamados["set"] == 0


def test_fromme_particular_nao_pausa_cliente(monkeypatch):
    """fromMe no chat particular não pausa outro cliente nem entra no pool."""
    import bot_whatsapp
    from barbearia import autonomia

    particular = "557591075838"
    cliente = TEL
    db.adicionar_sem_bot(particular, "amor")
    autonomia.salvar_ia({"pausa_ao_responder_min": 30})
    db.pausar_bot(cliente, 0)

    visto = []

    class _Pool:
        def submit(self, fn, *a, **k):
            visto.append(a)

    bot_whatsapp._pool = _Pool()
    bot_whatsapp._vistos.clear()

    bot_whatsapp.tratar_mensagem({
        "event": "messages.upsert",
        "instance": "barbearia",
        "data": {
            "key": {
                "remoteJid": f"{particular}@s.whatsapp.net",
                "fromMe": True,
                "id": "FROME-PART-1",
            },
            "message": {"conversation": "oi amor"},
            "messageType": "conversation",
        },
    })
    assert visto == []
    _, _, humano = db.carregar_conversa(cliente)
    assert float(humano or 0) == 0.0
    db.remover_sem_bot(particular)


def test_connection_update_open_drena_fila(monkeypatch):
    """Quando volta open, drena a fila sem passar por ciclo_salao/connect."""
    import bot_whatsapp
    from barbearia import evolution as evo

    chamados = {"drena": 0, "ciclo": 0}

    monkeypatch.setattr(evo, "estado_conexao", lambda instance=None: "open")
    monkeypatch.setattr(evo, "garantir_webhook", lambda instance=None, **k: True)
    monkeypatch.setattr(evo, "limpar_connecting", lambda instance=None: None)
    monkeypatch.setattr(
        bot_whatsapp.operacao, "sincronizar_wa_conectado",
        lambda instance, salao_id=None: {"trocou": False, "descartados": 0, "wa": "5575999990000"},
    )
    monkeypatch.setattr(
        bot_whatsapp.operacao, "drenar_fila",
        lambda sid, instance: chamados.__setitem__("drena", chamados["drena"] + 1) or 2,
    )
    monkeypatch.setattr(
        bot_whatsapp.operacao, "ciclo_salao",
        lambda salao: chamados.__setitem__("ciclo", chamados["ciclo"] + 1) or {},
    )
    monkeypatch.setattr(db, "contar_fila_envio", lambda salao_id=None: 0)

    bot_whatsapp.tratar_mensagem({
        "event": "CONNECTION_UPDATE",
        "instance": "barbearia",
        "data": {"state": "open"},
    })
    assert chamados["drena"] == 1 and chamados["ciclo"] == 0
