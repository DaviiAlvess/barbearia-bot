"""Autonomia do dono: flags, pendente, troca, clube off por padrão."""
from __future__ import annotations

import os
import secrets
import sys
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from barbearia import agenda, atendente, autonomia, db, tenancy  # noqa: E402
from tests.test_bot import AGORA, SABADO, TEL, FakeIA, _login_painel, _post  # noqa: E402


@pytest.fixture(autouse=True)
def _env_autonomia(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "CAMINHO_BANCO", str(tmp_path / "autonomia.db"))
    monkeypatch.setattr(agenda, "agora", lambda: AGORA)
    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    atendente._recentes.clear()
    tenancy.definir_salao(1)
    db.criar_tabelas()
    db.salvar_almoco_salao(modo="fixo", fixo={"inicio": "12:00", "fim": "13:00"})


def test_clube_desligado_por_padrao():
    assert autonomia.clube().get("ativo") is False


def test_ia_e_lembrete_defaults_e_persistencia():
    autonomia.salvar_ia({
        "modo": "manual",
        "personalidade": "custom",
        "tom": "direto",
        "conhecimento": "Tem café e estacionamento.",
        "confirmacao": "manual",
    })
    ia = autonomia.ia()
    assert ia["modo"] == "manual" and ia["confirmacao"] == "manual"
    assert "café" in ia["conhecimento"]
    assert ia["personalidade"] == "custom" and ia["tom"] == "direto"
    autonomia.salvar_ia({"modo": "automatico", "confirmacao": "automatica"})
    autonomia.salvar_lembrete({"modo": "manual", "antecedencia_min": 15})
    assert autonomia.lembrete()["modo"] == "manual"
    assert autonomia.lembrete()["antecedencia_min"] == 15
    autonomia.salvar_lembrete({"modo": "automatico", "antecedencia_min": 120})


def test_personalidade_preset_aplica_tom_e_flags():
    autonomia.salvar_ia({"personalidade": "vip"})
    ia = autonomia.ia()
    assert ia["personalidade"] == "vip"
    assert "VIP" in ia["tom"] or "vip" in ia["tom"].lower() or "refinada" in ia["tom"]
    assert ia["formalidade"] == "respeitoso"
    assert ia["usar_emoji"] is False
    assert ia["tamanho_resposta"] == "completa"

    autonomia.salvar_ia({
        "personalidade": "parceiro",
        "formalidade": "equilibrado",
        "usar_emoji": True,
        "tamanho_resposta": "media",
        "nome_assistente": "Rafa",
    })
    ia = autonomia.ia()
    assert ia["personalidade"] == "parceiro"
    assert ia["formalidade"] == "equilibrado"
    assert ia["usar_emoji"] is True
    assert ia["tamanho_resposta"] == "media"
    assert ia["nome_assistente"] == "Rafa"
    assert "parceiro" in ia["tom"].lower() or "barbearia" in ia["tom"].lower()


def test_tom_legado_sem_personalidade_nao_e_apagado_no_save():
    """Configs antigas sem chave personalidade não podem perder o tom custom."""
    import json

    db.salvar_config(
        "autonomia_ia",
        json.dumps({
            "modo": "automatico",
            "tom": "sotaque baiano forte, chama de meu rei",
            "conhecimento": "Tem estacionamento.",
            "confirmacao": "automatica",
        }, ensure_ascii=False),
    )
    ia = autonomia.ia()
    assert ia["personalidade"] == "custom"
    assert "sotaque baiano" in ia["tom"]

    autonomia.salvar_ia({
        "personalidade": "parceiro",  # UI legada / default
        "tom": "sotaque baiano forte, chama de meu rei",
        "conhecimento": "Tem estacionamento.",
    })
    ia2 = autonomia.ia()
    assert ia2["personalidade"] == "custom"
    assert "sotaque baiano" in ia2["tom"]


def test_persona_inclui_formalidade_e_emoji():
    from barbearia import persona

    autonomia.salvar_ia({
        "personalidade": "profissional",
        "formalidade": "respeitoso",
        "usar_emoji": False,
        "tamanho_resposta": "media",
        "nome_assistente": "Lucas",
        "conhecimento": "Tem Pix na hora.",
    })
    txt = persona.montar()
    assert "Formalidade" in txt or "formalidade" in txt.lower() or "sem gíria" in txt.lower()
    assert "não use emoji" in txt.lower() or "Emoji: não" in txt
    assert "Lucas" in txt
    assert "Pix" in txt
    # Nome das Automações manda na identidade (não fica preso em config.NOME_ATENDENTE).
    assert "Você é o Lucas," in txt
    assert "profissional" in txt.lower() or "objetivo" in txt.lower() or "educado" in txt.lower()


def test_persona_preset_vip_nao_forca_tom_parceiro():
    """Prompt fixo não pode mentir 'simpático/firme/leve' por cima do VIP."""
    from barbearia import persona

    autonomia.salvar_ia({"personalidade": "vip"})
    txt = persona.montar()
    assert "VIP" in txt or "vip" in txt.lower() or "refinada" in txt.lower() or "acolhedor" in txt.lower()
    assert "Não use emoji" in txt or "não use emoji" in txt.lower()
    # Linha antiga genérica de parceiro não deve sobrescrever o tom VIP.
    assert "Tom: simpático, firme, leve. Resolve." not in txt
    assert "Registro VIP" in txt or "refinado" in txt.lower()
    # Não pode obrigar gíria de parceiro em cima do VIP.
    assert 'Pode "beleza", "fechou"' not in txt


def test_persona_descontraido_e_profissional_diferem():
    from barbearia import persona

    autonomia.salvar_ia({"personalidade": "descontraido"})
    a = persona.montar()
    autonomia.salvar_ia({"personalidade": "profissional"})
    b = persona.montar()
    assert "Descontraído" in a or "descontraído" in a.lower() or "amigo" in a.lower()
    assert "Profissional" in b or "objetivo" in b.lower()
    assert "Registro descontraído" in a or "humor leve" in a.lower()
    assert "Registro profissional" in b or "sem gíria" in b.lower()
    assert a != b


def test_salvar_so_personalidade_puxa_flags_do_preset():
    autonomia.salvar_ia({"personalidade": "vip"})
    ia = autonomia.ia()
    assert ia["personalidade"] == "vip"
    assert ia["formalidade"] == "respeitoso"
    assert ia["usar_emoji"] is False
    assert ia["tamanho_resposta"] == "completa"
    autonomia.salvar_ia({"personalidade": "descontraido"})
    ia2 = autonomia.ia()
    assert ia2["personalidade"] == "descontraido"
    assert "descontraído" in ia2["tom"].lower() or "amigo" in ia2["tom"].lower()
    assert ia2["formalidade"] == "leve"
    assert ia2["usar_emoji"] is True


def test_agendar_pode_ficar_pendente(monkeypatch):
    autonomia.salvar_ia({"confirmacao": "manual"})
    r = agenda.agendar(TEL, "Guilherme", SABADO, "16:00", "Corte", "Rafael")
    assert r["status"] == "pendente" and r["aguarda_aprovacao"] is True
    # pendente ocupa slot e aparece para o cliente
    livres = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    assert livres["dia_todo_vago"] is False
    assert livres["total_ocupados"] >= 1
    assert "16:00" not in livres["livres_por_barbeiro"]["Rafael"]
    fut = agenda.agendamentos_futuros(TEL)
    assert any(x["id"] == r["id"] and x.get("aguarda_aprovacao") for x in fut)
    # chips da semana contam pendente (senão o dia parece vazio no painel)
    chip = agenda.resumo_dias(inicio=datetime.strptime(SABADO, "%Y-%m-%d").date(), dias=1)[0]
    assert chip["quantidade"] >= 1
    agenda.cancelar(TEL, r["id"])
    assert agenda.obter_agendamento(r["id"])["status"] == "cancelado"

    r2 = agenda.agendar(TEL, "Guilherme", SABADO, "16:00", "Corte", "Rafael")
    assert r2["status"] == "pendente"
    agenda.confirmar_pendente(r2["id"])
    ag = agenda.obter_agendamento(r2["id"])
    assert ag and ag["status"] == "confirmado"
    autonomia.salvar_ia({"confirmacao": "automatica"})


def test_confirmar_pendente_rejeita_mesmo_horario_de_outro():
    """Exclusão por horário (não por id) liberava double-book no mesmo slot."""
    autonomia.salvar_ia({"confirmacao": "manual"})
    pend = agenda.agendar(TEL, "Pendente", SABADO, "11:00", "Corte", "Rafael")
    with db.conexao() as con:
        con.execute(
            """INSERT INTO agendamentos
               (salao_id, telefone, nome_cliente, barbeiro, servico, preco, inicio, fim, status)
               VALUES (1, '5575222222222', 'Outro', 'Rafael', 'Corte', 30, ?, ?, 'confirmado')""",
            (f"{SABADO} 11:00", f"{SABADO} 11:30"),
        )
    with pytest.raises(agenda.ErroAgenda, match="já marcado|Não dá para confirmar"):
        agenda.confirmar_pendente(pend["id"])
    assert agenda.obter_agendamento(pend["id"])["status"] == "pendente"
    autonomia.salvar_ia({"confirmacao": "automatica"})


def test_faltas_exigem_aprovacao_mesmo_com_confirmacao_automatica():
    autonomia.salvar_ia({"confirmacao": "automatica"})
    autonomia.salvar_falta({"exigir_confirmacao_apos": 2})
    db.salvar_cliente(TEL, nome="Guilherme")
    with db.conexao() as con:
        con.execute(
            "UPDATE clientes SET faltas = 1 WHERE salao_id = 1 AND telefone = ?",
            (TEL,),
        )
    r1 = agenda.agendar(TEL, "Guilherme", SABADO, "16:00", "Corte", "Rafael")
    assert r1["status"] == "confirmado"
    with db.conexao() as con:
        con.execute(
            "UPDATE clientes SET faltas = 2 WHERE salao_id = 1 AND telefone = ?",
            (TEL,),
        )
    r = agenda.agendar(TEL, "Guilherme", SABADO, "16:30", "Corte", "Rafael")
    assert r["status"] == "pendente" and r["aguarda_aprovacao"] is True
    autonomia.salvar_falta({"exigir_confirmacao_apos": 2})


def test_agendar_sem_deadlock_sqlite():
    """Leituras de autonomia/faltas não podem abrir 2ª conexão dentro do IMMEDIATE."""
    import time

    t0 = time.perf_counter()
    for i, hora in enumerate(("09:00", "09:30", "10:00")):
        agenda.agendar(f"557599999{i:04d}", f"C{i}", SABADO, hora, "Corte", "Rafael")
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0, f"agendar lento ({elapsed:.2f}s) — possível deadlock SQLite"


def test_trocar_horarios_entre_clientes():
    from datetime import datetime, timedelta

    a = agenda.agendar(TEL, "A", SABADO, "09:30", "Corte", "Rafael")
    b = agenda.agendar("5575999990001", "B", SABADO, "10:00", "Barba", "Rafael")
    mins_corte = agenda._minutos_do_servico("Corte")
    mins_barba = agenda._minutos_do_servico("Barba")
    agenda.trocar_horarios(a["id"], b["id"])
    aa, bb = agenda.obter_agendamento(a["id"]), agenda.obter_agendamento(b["id"])
    assert aa["inicio"].endswith("10:00") and bb["inicio"].endswith("09:30")
    # fim recalculado pela duração do serviço (não herda o fim do outro)
    assert datetime.strptime(aa["fim"], agenda.FMT) == (
        datetime.strptime(aa["inicio"], agenda.FMT) + timedelta(minutes=mins_corte)
    )
    assert datetime.strptime(bb["fim"], agenda.FMT) == (
        datetime.strptime(bb["inicio"], agenda.FMT) + timedelta(minutes=mins_barba)
    )


def test_trocar_horarios_rejeita_cruzamento_de_duracao():
    # Barba 30min @10:00 + Corte+Barba 60min @10:30. Trocar → longo em 10:00 cruza o curto.
    barba = agenda.agendar(TEL, "B", SABADO, "10:00", "Barba", "Rafael")
    longo = agenda.agendar("5575999990001", "C", SABADO, "10:30", "Corte + Barba", "Rafael")
    with pytest.raises(agenda.ErroAgenda, match="cruzam|não cabe"):
        agenda.trocar_horarios(barba["id"], longo["id"])
    assert agenda.obter_agendamento(barba["id"])["inicio"].endswith("10:00")
    assert agenda.obter_agendamento(longo["id"])["inicio"].endswith("10:30")


def test_painel_configuracoes_e_clube(monkeypatch):
    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    c = TestClient(painel.app)
    _login_painel(c)
    r = c.get("/configuracoes")
    assert r.status_code == 200 and "Automações" in r.text and "Base de conhecimento" in r.text
    assert "Personalidade" in r.text
    assert "Parceiro da casa" in r.text and "Atendimento VIP" in r.text
    assert "ia_personalidade" in r.text and "ia_formalidade" in r.text
    assert "com quantos minutos de antecedência" in r.text
    assert "meia hora" in r.text or "2 h" in r.text or "2 horas" in r.text
    assert "IA humaniza" in r.text and "Texto fixo" in r.text
    assert "atendimento automático" in r.text
    assert "Testar tom" in r.text and 'action=/configuracoes/teste-tom' in r.text
    assert "Quanto custa o corte?" in r.text
    assert "Horário de funcionamento" in r.text
    assert 'name="abre_1"' in r.text and 'name="fecha_5"' in r.text
    # Salva personalidade + chips + horário via POST
    post = _post(
        c,
        "/configuracoes",
        data={
            "ia_modo": "automatico",
            "ia_confirmacao": "automatica",
            "ia_personalidade": "descontraido",
            "ia_formalidade": "leve",
            "ia_emoji": "1",
            "ia_tamanho": "media",
            "ia_nome_assistente": "João",
            "ia_tom": "",
            "ia_conhecimento": "Tem café.",
            "ia_extras": "",
            "ia_pausa_min": "30",
            "fechado_0": "1",
            "abre_1": "10:00",
            "fecha_1": "18:00",
            "abre_2": "09:00",
            "fecha_2": "19:00",
            "abre_3": "09:00",
            "fecha_3": "19:00",
            "abre_4": "09:00",
            "fecha_4": "20:00",
            "abre_5": "08:00",
            "fecha_5": "17:00",
            "fechado_6": "1",
            "lem_modo": "automatico",
            "lem_estilo": "ia",
            "lem_min": "120",
            "lem_modelo": "Oi {nome}",
            "fila_estilo": "ia",
            "fila_proximo": "Vem {nome}",
            "fila_atraso": "Atraso {atraso_min}",
            "ret_modo": "manual",
            "ret_estilo": "ia",
            "ret_dias": "20",
            "ret_modelo": "Volta {nome}",
            "fal_estilo": "ia",
            "fal_n": "2",
            "fal_modelo": "Falta {nome}",
            "pos_modo": "automatico",
            "pos_estilo": "ia",
            "pos_min": "30",
            "pos_modelo": "Nota {nome}",
            "clube_cob": "manual",
            "clube_estilo": "ia",
            "clube_dias": "2",
        },
        follow_redirects=False,
    )
    assert post.status_code == 303
    ia = autonomia.ia()
    assert ia["personalidade"] == "descontraido"
    assert ia["nome_assistente"] == "João"
    assert ia["usar_emoji"] is True
    assert ia["tamanho_resposta"] == "media"
    assert "café" in ia["conhecimento"].lower() or "café" in ia["conhecimento"]
    assert autonomia.horarios_funcionamento()[1] == ("10:00", "18:00")
    assert autonomia.horarios_funcionamento()[0] is None
    assert c.get("/clube", follow_redirects=False).status_code == 303
    autonomia.salvar_clube({"ativo": True})
    try:
        r = c.get("/clube")
        assert r.status_code == 200 and "Clube" in r.text
    finally:
        autonomia.salvar_clube({"ativo": False})


def test_retencao_automatica_monta_convite():
    autonomia.salvar_retencao({"modo": "automatico", "dias_sem_corte": 20, "modelo": "Oi {nome} volta"})
    db.salvar_cliente(TEL, nome="Guilherme")
    with db.conexao() as con:
        con.execute(
            """INSERT INTO agendamentos
               (salao_id, telefone, nome_cliente, barbeiro, servico, preco, inicio, fim, status)
               VALUES (1, ?, 'Guilherme', 'Rafael', 'Corte', 35,
                       '2026-10-01 10:00', '2026-10-01 10:40', 'confirmado')""",
            (TEL,),
        )
    msgs = autonomia.convites_retencao_pendentes()
    assert len(msgs) == 1 and msgs[0][0] == TEL and "Guilherme" in msgs[0][1]
    assert autonomia.convites_retencao_pendentes() == []  # mesmo dia não repete
    autonomia.salvar_retencao({"modo": "manual"})


def test_pausa_ao_responder_config_clamp():
    autonomia.salvar_ia({"pausa_ao_responder_min": 999})
    assert autonomia.ia()["pausa_ao_responder_min"] == 240
    autonomia.salvar_ia({"pausa_ao_responder_min": 30})


def test_reabre_lembrete_e_avaliacao_se_envio_falhar(monkeypatch):
    from barbearia.atendente import Atendente

    ag = agenda.agendar(TEL, "Carlos", "2026-11-20", "15:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 20, 13, 30))

    def canal_quebra(telefone, texto):
        raise RuntimeError("whatsapp down")

    bot = Atendente(FakeIA([]), enviar=canal_quebra)
    assert bot.enviar_programadas() == 0
    row = agenda.obter_agendamento(ag["id"])
    assert int(row["lembrete_proximo"] or 0) == 0

    # Pós: claim + falha reabre pedido_avaliacao
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 20, 16, 0))
    autonomia.salvar_pos({"modo": "automatico", "minutos_apos": 5, "estilo": "fixo"})
    bot2 = Atendente(FakeIA([]), enviar=canal_quebra)
    assert bot2.enviar_programadas() >= 0
    row2 = agenda.obter_agendamento(ag["id"])
    # se chegou a claimar avaliação e falhou, volta a 0
    assert int(row2["pedido_avaliacao"] or 0) == 0


def test_painel_pedir_avaliacao_manual(monkeypatch):
    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    autonomia.salvar_pos({"modo": "manual", "estilo": "fixo", "modelo": "Nota {nome}?"})
    ag = agenda.agendar(TEL, "Ana", SABADO, "09:00", "Corte", "Rafael")
    # fim já passou
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 21, 12, 0))
    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(
        c,
        "/agenda/avaliacao",
        data={"id": ag["id"], "data": SABADO},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert int(agenda.obter_agendamento(ag["id"])["pedido_avaliacao"] or 0) == 1


def test_painel_cancelar_avisa_lista_espera(monkeypatch):
    """Cancelar na Agenda deve avisar lista de espera (UI promete isso)."""
    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    autonomia.salvar_fila({"avisar_espera": True})
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    agenda.entrar_lista_espera("5575999990099", SABADO, "Corte", "Diego")
    enviados: list[tuple[str, str]] = []

    def fake_enviar(telefone, texto):
        enviados.append((telefone, texto))

    monkeypatch.setattr(painel, "_enviar_whats_cliente", fake_enviar)
    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(
        c,
        "/cancelar",
        data={"id": ag["id"], "data": SABADO},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert enviados and enviados[0][0] == "5575999990099"
    assert "vaga" in enviados[0][1].lower() or "abriu" in enviados[0][1].lower()
    assert agenda.quem_esperava(SABADO, "Diego") == []


def test_lista_espera_nao_marca_avisado_se_envio_falha(monkeypatch):
    """Falha no WhatsApp não pode silenciar a espera para sempre (avisado=1 cedo)."""
    import painel
    from barbearia import ferramentas

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    autonomia.salvar_fila({"avisar_espera": True})
    livres = agenda.horarios_livres(SABADO, "Corte", "Diego")["livres_por_barbeiro"]["Diego"]
    ids = []
    for i, hora in enumerate(livres):
        ids.append(
            agenda.agendar(f"55758800{i:04d}", f"C{i}", SABADO, hora, "Corte", "Diego")["id"]
        )
    assert agenda.horarios_livres(SABADO, "Corte", "Diego")["total_livres"] == 0
    espera_tel = "5575999990088"
    agenda.entrar_lista_espera(espera_tel, SABADO, "Corte", "Diego")

    def boom(telefone, texto):
        raise RuntimeError("whatsapp down")

    monkeypatch.setattr(painel, "_enviar_whats_cliente", boom)
    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(
        c,
        "/cancelar",
        data={"id": ids[0], "data": SABADO},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert agenda.obter_agendamento(ids[0])["status"] == "cancelado"
    with db.conexao() as con:
        row = con.execute(
            "SELECT avisado FROM lista_espera WHERE telefone = ?", (espera_tel,),
        ).fetchone()
    assert int(row["avisado"] or 0) == 0
    pendentes = agenda.quem_esperava(SABADO, "Diego")
    assert any(p["telefone"] == espera_tel for p in pendentes)
    enviados: list[tuple[str, str]] = []
    ferramentas.avisar_lista_espera(
        SABADO, "Diego", lambda t, m: enviados.append((t, m)),
    )
    assert enviados and enviados[0][0] == espera_tel
    assert agenda.quem_esperava(SABADO, "Diego") == []


def test_remarcar_preserva_status_confirmado_com_aprovacao_manual():
    """Remarcar não pode cancelar confirmado e deixar só pendente no lugar."""
    autonomia.salvar_ia({"confirmacao": "automatica"})
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    assert ag["status"] == "confirmado"
    autonomia.salvar_ia({"confirmacao": "manual"})
    r = agenda.remarcar(TEL, ag["id"], SABADO, "11:00", "Rafael")
    novo = agenda.obter_agendamento(r["novo"]["id"])
    antigo = agenda.obter_agendamento(ag["id"])
    assert antigo["status"] == "cancelado"
    assert novo["status"] == "confirmado"
    autonomia.salvar_ia({"confirmacao": "automatica"})


def test_painel_falta_avisa_lista_espera(monkeypatch):
    """Falta libera horário — lista de espera precisa ser avisada (paridade cancelar)."""
    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    autonomia.salvar_fila({"avisar_espera": True})
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    agenda.entrar_lista_espera("5575999990098", SABADO, "Corte", "Diego")
    enviados: list[tuple[str, str]] = []

    def fake_enviar(telefone, texto):
        enviados.append((telefone, texto))

    monkeypatch.setattr(painel, "_enviar_whats_cliente", fake_enviar)
    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(
        c,
        "/agenda/falta",
        data={"id": ag["id"], "data": SABADO, "avisar": "0"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert any(t == "5575999990098" for t, _ in enviados)
    assert agenda.obter_agendamento(ag["id"])["status"] == "falta"


def test_painel_lembrete_manual_nao_envia_vazio(monkeypatch):
    """Modelo vazio + estilo fixo não pode mandar balão em branco."""
    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    autonomia.salvar_lembrete({
        "estilo": "fixo", "modelo": "", "incluir_endereco": False, "maps_url": "",
    })
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    enviados: list[tuple[str, str]] = []
    monkeypatch.setattr(painel, "_enviar_whats_cliente", lambda t, x: enviados.append((t, x)))
    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(
        c,
        "/agenda/lembrete",
        data={"id": ag["id"], "data": SABADO},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert enviados and (enviados[0][1] or "").strip()
    assert "Ana" in enviados[0][1] or "10:00" in enviados[0][1]


def test_estilo_fixo_e_ia_no_aviso():
    autonomia.salvar_lembrete({
        "estilo": "fixo",
        "modelo": "Oi {nome}, horário às {hora}.",
    })
    fixo = autonomia.montar_aviso(
        estilo="fixo",
        modelo="Oi {nome}, horário às {hora}.",
        tarefa="lembrete",
        nome="Gui",
        hora="10:00",
    )
    assert fixo == "Oi Gui, horário às 10:00."
    # placeholders {{nome}} da UI também funcionam
    assert autonomia.render_modelo("Oi {{nome}}", nome="Gui") == "Oi Gui"

    class Fake:
        def gerar(self, instrucoes, historico, ferramentas):
            assert "humanizado" in instrucoes.lower() or "pessoa real" in instrucoes.lower()
            return {"role": "model", "parts": [{"text": "E aí Gui, te espero às 10h ✂️"}]}

    ia_txt = autonomia.montar_aviso(
        estilo="ia",
        modelo="Oi {nome}, horário às {hora}.",
        tarefa="lembrete",
        cliente_ia=Fake(),
        nome="Gui",
        hora="10:00",
    )
    assert "Gui" in ia_txt and "10" in ia_txt
    autonomia.salvar_lembrete({"estilo": "ia"})


def test_preview_resposta_cliente_sem_chave():
    out = autonomia.preview_resposta_cliente("")
    assert out["ok"] is False and "pergunta" in out["erro"].lower()
    out2 = autonomia.preview_resposta_cliente("quanto custa?")
    assert out2["ok"] is False
    assert "gemini" in out2["erro"].lower() or "chave" in out2["erro"].lower()


def test_preview_resposta_cliente_com_fake(monkeypatch):
    autonomia.salvar_ia({
        "personalidade": "custom",
        "tom": "bem seco e curto",
        "conhecimento": "Estacionamento na frente.",
    })

    class FakeGem:
        def gerar(self, instrucoes, historico, ferramentas):
            assert ferramentas == []
            assert "TESTE DE TOM" in instrucoes or "tom" in instrucoes.lower()
            assert "não escreva" in instrucoes.lower() or "colchetes" in instrucoes.lower()
            assert historico and "quanto custa" in historico[-1]["parts"][0]["text"].lower()
            assert "Agenda REAL" in historico[-1]["parts"][0]["text"]
            return {
                "role": "model",
                "parts": [{"text": "Corte tá 45. Quer marcar?"}],
            }

    monkeypatch.setattr(autonomia, "_cliente_gemini", lambda: FakeGem())
    out = autonomia.preview_resposta_cliente("quanto custa o corte?")
    assert out["ok"] is True
    assert "45" in out["resposta"]
    assert out["tom"] == "bem seco e curto"
    assert out["personalidade"] == "custom"
    assert out["pergunta"] == "quanto custa o corte?"
    assert len(out["turnos"]) == 2
    assert out["turnos"][0]["r"] == "c" and out["turnos"][1]["r"] == "b"


def test_preview_remove_vazamento_de_ferramentas(monkeypatch):
    autonomia.salvar_ia({"personalidade": "custom", "tom": "leve"})

    class FakeGem:
        def gerar(self, instrucoes, historico, ferramentas):
            return {
                "role": "model",
                "parts": [{
                    "text": (
                        "[lembrar_cliente nome=Carlos] [resolver_data hoje] "
                        "[ver_horarios_livres] E aí, Carlos! Hoje tenho horários "
                        "a partir das 13:00."
                    ),
                }],
            }

    monkeypatch.setattr(autonomia, "_cliente_gemini", lambda: FakeGem())
    out = autonomia.preview_resposta_cliente("tem horário hoje?")
    assert out["ok"] is True
    assert "[" not in out["resposta"]
    assert "lembrar_cliente" not in out["resposta"]
    assert "ver_horarios_livres" not in out["resposta"]
    assert "Carlos" in out["resposta"] and "13:00" in out["resposta"]


def test_limpar_texto_preview_tags():
    bruto = (
        "[lembrar_cliente nome=Carlos] [resolver_data hoje] "
        "[ver_horarios_livres] E aí, Carlos!"
    )
    limpo = autonomia._limpar_texto_preview(bruto)
    assert "[" not in limpo
    assert "E aí, Carlos!" in limpo


def test_formatar_horas_por_periodo_lista_completa():
    txt = autonomia._formatar_horas_por_periodo([
        "09:00", "11:00", "11:30", "13:00", "14:00", "15:00", "18:30",
    ])
    assert "manhã: 09:00, 11:00, 11:30" in txt
    assert "tarde: 13:00, 14:00, 15:00" in txt
    assert "noite: 18:30" in txt
    assert txt.index("manhã") < txt.index("tarde") < txt.index("noite")
    # Hoje de tarde: só o que ainda existe na lista — sem inventar manhã
    so_tarde = autonomia._formatar_horas_por_periodo(["13:00", "14:00", "15:00", "18:30"])
    assert "manhã" not in so_tarde
    assert "tarde:" in so_tarde and "noite:" in so_tarde


def test_preview_instrui_listar_todos_horarios(monkeypatch):
    class FakeGem:
        def gerar(self, instrucoes, historico, ferramentas):
            assert "amanhã" in instrucoes.lower() or "hoje" in instrucoes.lower()
            blob = historico[-1]["parts"][0]["text"]
            assert "Agenda REAL" in blob
            assert "HOJE" in blob and "AMANHÃ" in blob
            assert (
                "liste TODOS" in blob
                or "TODOS os vagos" in blob
                or "copie HH:MM SÓ da lista" in blob
            )
            assert "min cadastrados" in blob or "Duração de cada serviço" in blob
            return {"role": "model", "parts": [{
                "text": (
                    "Hoje ainda tem à tarde 13:00, 14:00 e 15:00. "
                    "Qual você prefere?"
                ),
            }]}

    monkeypatch.setattr(autonomia, "_cliente_gemini", lambda: FakeGem())
    out = autonomia.preview_resposta_cliente("davi, quais são os horários de hoje?")
    assert out["ok"]
    assert "13:00" in out["resposta"]
    # Não inventou manhã na resposta de hoje à tarde
    assert "11:00" not in out["resposta"]


def test_duracao_cadastrada_muda_horarios_livres():
    db.salvar_servicos({"Corte": (40.0, 30), "Corte longo": (70.0, 90)})
    curtos = agenda.horarios_livres(SABADO, "Corte")["total_livres"]
    longos = agenda.horarios_livres(SABADO, "Corte longo")["total_livres"]
    assert curtos > longos


def test_linha_livres_hoje_bloqueia_horario_passado(monkeypatch):
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 19, 11, 5))
    hoje = agenda.agora().date()
    linha = autonomia._linha_livres_dia(hoje, "Corte")
    assert "11:00" not in linha
    assert "relógio 11:05" in linha
    assert "proibido" in linha.lower()
    assert "11:30" in linha


def test_fatos_preview_proibe_inventer_manha_passada(monkeypatch):
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 19, 11, 5))

    class FakeGem:
        def gerar(self, instrucoes, historico, ferramentas):
            blob = historico[-1]["parts"][0]["text"]
            fatos = blob.split("Cliente no WhatsApp:")[0]
            # Linha da agenda de HOJE (com slots), não a regra genérica.
            linha_hoje = next(
                (
                    ln for ln in fatos.splitlines()
                    if "[HOJE — relógio" in ln and "manhã:" in ln
                ),
                "",
            )
            assert linha_hoje, fatos[:800]
            assert "11:00" not in linha_hoje
            assert "11:30" in linha_hoje
            assert "proibido" in fatos.lower() or "ignore" in fatos.lower()
            assert "fora da lista" in instrucoes.lower() or "proibido" in instrucoes.lower()
            return {"role": "model", "parts": [{"text": "De manhã só 11:30. Serve?"}]}

    monkeypatch.setattr(autonomia, "_cliente_gemini", lambda: FakeGem())
    out = autonomia.preview_resposta_cliente(
        "de manha não tem nem um horario disponivel?"
    )
    assert out.get("ok"), out
    assert "11:00" not in out["resposta"]
    assert "11:30" in out["resposta"]


def test_preview_resposta_cliente_multi_turno(monkeypatch):
    autonomia.salvar_ia({"personalidade": "custom", "tom": "curto"})
    chamadas = []

    class FakeGem:
        def gerar(self, instrucoes, historico, ferramentas):
            chamadas.append(historico)
            # 2ª mensagem: histórico já tem o turno anterior
            n = len(historico)
            if n == 1:
                return {"role": "model", "parts": [{"text": "Oi! Qual seu nome?"}]}
            assert n >= 3  # user, model, user
            assert "Marcos" in historico[-1]["parts"][0]["text"]
            return {"role": "model", "parts": [{"text": "Beleza Marcos, quer marcar?"}]}

    monkeypatch.setattr(autonomia, "_cliente_gemini", lambda: FakeGem())
    t1 = autonomia.preview_resposta_cliente("oi")
    assert t1["ok"] and "Oi!" in t1["resposta"]
    t2 = autonomia.preview_resposta_cliente("Marcos", historico=t1["turnos"])
    assert t2["ok"] and "Marcos" in t2["resposta"]
    assert len(t2["turnos"]) == 4
    assert [x["r"] for x in t2["turnos"]] == ["c", "b", "c", "b"]
    assert len(chamadas) == 2


def test_cookie_teste_tom_aceita_acentos():
    import painel

    turnos = [
        {"r": "c", "t": "tem horário amanhã?"},
        {"r": "b", "t": "E aí! Amanhã tenho às 14:00 com o João."},
    ]
    token = painel._cookie_hist_teste_tom(turnos)
    # Cookie HTTP = latin-1; base64/assinatura precisam ser ASCII.
    token.encode("latin-1")
    assert "." in token
    dados, sig = token.rsplit(".", 1)
    assert secrets.compare_digest(sig, painel._assinar(dados))
    payload = painel._decodificar_hist_teste_tom(dados)
    assert payload and payload[0]["t"].startswith("tem horário")


def test_painel_teste_tom_endpoint(monkeypatch):
    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    c = TestClient(painel.app)
    _login_painel(c)

    class FakeGem:
        def __init__(self):
            self.n = 0

        def gerar(self, instrucoes, historico, ferramentas):
            self.n += 1
            if self.n == 1:
                return {"role": "model", "parts": [{"text": "Aqui é só barbearia, fechou?"}]}
            return {
                "role": "model",
                "parts": [{"text": "Amanhã tenho 13:00, 14:30 e 16:00. Quer marcar?"}],
            }

    fake = FakeGem()
    monkeypatch.setattr(autonomia, "_cliente_gemini", lambda: fake)
    post = _post(
        c,
        "/configuracoes/teste-tom",
        data={"teste_pergunta": "quem ganhou o BBB?"},
        follow_redirects=False,
    )
    assert post.status_code == 303
    loc = post.headers.get("location") or ""
    assert "#teste-tom" in loc
    assert "painel_teste_tom" in post.cookies
    r = c.get(loc.split("#")[0])
    assert r.status_code == 200
    assert "Aqui é só barbearia" in r.text
    assert "quem ganhou o BBB" in r.text
    assert "Continuar conversa" in r.text
    assert "Reiniciar conversa" in r.text
    # 2ª mensagem com acentos — antes estourava UnicodeEncodeError no cookie
    post2 = _post(
        c,
        "/configuracoes/teste-tom",
        data={"teste_pergunta": "tem horário amanhã?"},
        follow_redirects=False,
    )
    assert post2.status_code == 303, post2.text[:300]
    r2 = c.get((post2.headers.get("location") or "").split("#")[0])
    assert "13:00" in r2.text
    assert "quem ganhou o BBB" in r2.text  # histórico preservado
    assert "2 mensagem" in r2.text
    assert r2.text.count("Reiniciar conversa") >= 1
    # Reiniciar
    limpar = _post(
        c,
        "/configuracoes/teste-tom",
        data={"acao": "limpar"},
        follow_redirects=False,
    )
    assert limpar.status_code == 303
    r3 = c.get("/configuracoes")
    assert "Aqui é só barbearia" not in r3.text
    assert "Ver como a IA responde" in r3.text
    assert "Reiniciar conversa" not in r3.text


def test_novo_salao_tem_mesmas_capacidades_sem_herdar_dados():
    from barbearia import contas

    autonomia.salvar_ia({"conhecimento": "SO_PRINCIPAL"})
    autonomia.salvar_clube({"ativo": True})
    sid2 = contas.criar_salao("loja-audit", "Loja Audit", "Rua X", "5575990001111")
    tenancy.definir_salao(sid2)
    try:
        assert autonomia.ia().get("conhecimento", "") == ""
        assert autonomia.clube().get("ativo") is False
        assert autonomia.lembrete().get("modo") == "manual"
        assert autonomia.pos().get("modo") == "off"
        assert autonomia.followup().get("modo") == "off"
        assert autonomia.fila().get("avisar_espera") is False
        assert autonomia.ia().get("modo") == "automatico"
        # não herda os exemplos do config.py (barbeiros/preços/endereço fictícios)
        assert db.listar_servicos() == {} and db.listar_barbeiros() == {}
        assert {p["item"] for p in contas.pendencias(sid2) if p["bloqueia"]} == {
            "servicos", "profissionais"}
    finally:
        tenancy.definir_salao(1)
        autonomia.salvar_clube({"ativo": False})
