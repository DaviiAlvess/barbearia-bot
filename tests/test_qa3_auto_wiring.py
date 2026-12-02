"""QA3 exploratório: wiring Automações (lembrete / pós / espera / presets) vs UI."""
from __future__ import annotations

import os
import sys
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from barbearia import agenda, atendente, autonomia, db, persona, tenancy  # noqa: E402
from tests.test_bot import AGORA, SABADO, TEL, FakeIA, _login_painel, _post  # noqa: E402


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "CAMINHO_BANCO", str(tmp_path / "qa3_auto.db"))
    monkeypatch.setattr(agenda, "agora", lambda: AGORA)
    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    atendente._recentes.clear()
    tenancy.definir_salao(1)
    db.criar_tabelas()


def test_lembrete_modo_manual_bloqueia_automatico_mas_agenda_dispara(monkeypatch):
    """UI: 'Só na Agenda' → worker não manda; botão Lembrete ainda funciona."""
    import painel

    autonomia.salvar_lembrete({
        "modo": "manual",
        "estilo": "fixo",
        "modelo": "Lembrete {nome} às {hora}",
        "incluir_endereco": False,
        "maps_url": "",
        "antecedencia_min": 120,
    })
    ag = agenda.agendar(TEL, "Carlos", "2026-11-20", "15:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 20, 13, 30))
    assert agenda.lembretes_pendentes() == []
    assert atendente.Atendente(FakeIA([])).mensagens_programadas() == []

    enviados = []
    monkeypatch.setattr(painel, "_enviar_whats_cliente", lambda t, x: enviados.append((t, x)))
    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(
        c, "/agenda/lembrete",
        data={"id": ag["id"], "data": "2026-11-20"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert enviados and "Carlos" in enviados[0][1] and "15:00" in enviados[0][1]
    assert int(agenda.obter_agendamento(ag["id"])["lembrete_proximo"] or 0) == 1


def test_lembrete_inclui_maps_e_respeita_endereco_off(monkeypatch):
    autonomia.salvar_lembrete({
        "modo": "automatico",
        "estilo": "fixo",
        "modelo": "Oi {nome} às {hora}",
        "incluir_endereco": False,
        "maps_url": "https://maps.example/salao",
        "antecedencia_min": 120,
    })
    agenda.agendar(TEL, "Carlos", "2026-11-20", "15:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 20, 13, 30))
    msgs = atendente.Atendente(FakeIA([])).mensagens_programadas()
    assert len(msgs) == 1
    txt = msgs[0][1]
    assert "https://maps.example/salao" in txt
    if db.endereco():
        assert db.endereco() not in txt


def test_pos_off_nao_dispara_nem_mostra_botao(monkeypatch):
    import painel

    autonomia.salvar_pos({"modo": "off", "estilo": "fixo"})
    ag = agenda.agendar(TEL, "Ana", SABADO, "09:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 21, 12, 0))
    assert agenda.avaliacoes_pendentes() == []
    assert atendente.Atendente(FakeIA([])).mensagens_programadas() == []

    c = TestClient(painel.app)
    _login_painel(c)
    html = c.get(f"/?data={SABADO}").text
    assert "Pedir avaliação" not in html

    r = _post(
        c, "/agenda/avaliacao",
        data={"id": ag["id"], "data": SABADO},
        follow_redirects=False,
    )
    assert r.status_code == 303
    loc = (r.headers.get("location") or "").lower()
    assert "erro" in loc or "desligado" in loc


def test_pos_manual_nao_automatico_mas_botao_aparece(monkeypatch):
    import painel

    autonomia.salvar_pos({
        "modo": "manual", "estilo": "fixo",
        "modelo": "Nota {nome}?", "minutos_apos": 5,
    })
    ag = agenda.agendar(TEL, "Ana", SABADO, "09:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 21, 12, 0))
    assert agenda.avaliacoes_pendentes() == []

    c = TestClient(painel.app)
    _login_painel(c)
    html = c.get(f"/?data={SABADO}").text
    assert "Pedir avaliação" in html
    enviados = []
    monkeypatch.setattr(painel, "_enviar_whats_cliente", lambda t, x: enviados.append((t, x)))
    r = _post(
        c, "/agenda/avaliacao",
        data={"id": ag["id"], "data": SABADO},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert enviados and "Ana" in enviados[0][1]
    assert int(agenda.obter_agendamento(ag["id"])["pedido_avaliacao"] or 0) == 1


def test_preset_vip_flui_ate_persona_e_painel_post(monkeypatch):
    import painel

    autonomia.salvar_ia({"personalidade": "vip"})
    ia = autonomia.ia()
    assert ia["personalidade"] == "vip"
    assert ia["usar_emoji"] is False
    txt = persona.montar()
    assert "VIP" in txt or "refinada" in txt.lower() or "acolhedor" in txt.lower()
    assert "Tom: simpático, firme, leve. Resolve." not in txt

    c = TestClient(painel.app)
    _login_painel(c)
    page = c.get("/configuracoes").text
    assert "Atendimento VIP" in page and "Parceiro da casa" in page
    assert "presets" in page
    post = _post(
        c, "/configuracoes",
        data={
            "ia_modo": "automatico",
            "ia_confirmacao": "automatica",
            "ia_personalidade": "vip",
            "ia_formalidade": "respeitoso",
            "ia_emoji": "0",
            "ia_tamanho": "completa",
            "ia_nome_assistente": "",
            "ia_tom": autonomia.PERSONALIDADES["vip"]["tom"],
            "ia_conhecimento": "",
            "ia_extras": "",
            "ia_pausa_min": "30",
            "lem_modo": "automatico",
            "lem_estilo": "ia",
            "lem_min": "90",
            "lem_modelo": "Oi {nome}",
            "fila_estilo": "fixo",
            "fila_proximo": "Vem {nome}",
            "fila_atraso": "Atraso {atraso_min}",
            "ret_modo": "off",
            "ret_estilo": "ia",
            "ret_dias": "20",
            "ret_modelo": "Volta {nome}",
            "fal_estilo": "ia",
            "fal_n": "2",
            "fal_modelo": "Falta {nome}",
            "pos_modo": "manual",
            "pos_estilo": "fixo",
            "pos_min": "45",
            "pos_modelo": "Nota {nome}",
            "clube_cob": "manual",
            "clube_estilo": "ia",
            "clube_dias": "2",
        },
        follow_redirects=False,
    )
    assert post.status_code == 303
    assert autonomia.ia()["personalidade"] == "vip"
    assert autonomia.lembrete()["antecedencia_min"] == 90
    assert autonomia.pos()["modo"] == "manual"
    assert autonomia.pos()["minutos_apos"] == 45
    assert autonomia.fila()["estilo"] == "fixo"


def test_ui_lista_espera_promete_falta_e_cancelar():
    """Com gente na espera, Agenda promete aviso em cancelamento/falta; Automações sem modelo próprio."""
    import painel

    agenda.entrar_lista_espera("5575999990097", SABADO, "Corte", "Diego")
    c = TestClient(painel.app)
    _login_painel(c)
    agenda_html = c.get(f"/?data={SABADO}").text
    assert "Lista de espera" in agenda_html
    assert "cancelamento ou falta" in agenda_html.lower()
    auto = c.get("/configuracoes").text
    assert "Automações" in auto
    assert "modelo_espera" not in auto.lower()


def test_fila_textos_do_painel_chegam_nos_botoes(monkeypatch):
    import painel

    autonomia.salvar_fila({
        "estilo": "fixo",
        "modelo_proximo": "CHAMAR {nome} agora",
        "modelo_atraso": "ATRASO {atraso_min} pra {nome}",
    })
    a = agenda.agendar(TEL, "A", SABADO, "09:00", "Corte", "Rafael")
    agenda.agendar("5575999990002", "Bruno", SABADO, "09:30", "Corte", "Rafael")
    enviados = []
    monkeypatch.setattr(painel, "_enviar_whats_cliente", lambda t, x: enviados.append((t, x)))
    c = TestClient(painel.app)
    _login_painel(c)
    r1 = _post(
        c, "/agenda/chamar-proximo",
        data={"id": a["id"], "data": SABADO},
        follow_redirects=False,
    )
    assert r1.status_code == 303
    assert any("CHAMAR" in m and "Bruno" in m for _, m in enviados)
    enviados.clear()
    r2 = _post(
        c, "/agenda/avisar-atraso",
        data={"id": a["id"], "data": SABADO, "atraso_min": "20"},
        follow_redirects=False,
    )
    assert r2.status_code == 303
    assert any("ATRASO 20" in m and "Bruno" in m for _, m in enviados)


@pytest.mark.xfail(
    reason="P2: fallback hardcoded de lembrete ignora incluir_endereco=False quando modelo vazio",
    strict=False,
)
def test_lembrete_fallback_respeita_incluir_endereco_off(monkeypatch):
    """Modelo vazio + texto fixo não pode reintroduzir endereço se o dono desligou."""
    autonomia.salvar_lembrete({
        "modo": "automatico",
        "estilo": "fixo",
        "modelo": "",
        "incluir_endereco": False,
        "maps_url": "",
        "antecedencia_min": 120,
    })
    assert db.endereco()  # salão tem endereço cadastrado
    agenda.agendar(TEL, "Carlos", "2026-11-20", "15:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 20, 13, 30))
    msgs = atendente.Atendente(FakeIA([])).mensagens_programadas()
    assert len(msgs) == 1
    assert db.endereco() not in msgs[0][1]


def test_pos_respeita_minutos_apos(monkeypatch):
    autonomia.salvar_pos({
        "modo": "automatico", "estilo": "fixo",
        "minutos_apos": 60, "modelo": "N {nome}",
    })
    agenda.agendar(TEL, "Ana", SABADO, "09:00", "Corte", "Rafael")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 21, 10, 10))
    assert agenda.avaliacoes_pendentes() == []
    with db.conexao() as con:
        con.execute("UPDATE agendamentos SET pedido_avaliacao = 0")
    monkeypatch.setattr(agenda, "agora", lambda: datetime(2026, 11, 21, 10, 45))
    assert len(agenda.avaliacoes_pendentes()) == 1
