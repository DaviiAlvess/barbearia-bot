"""Autonomia do dono: flags, pendente, troca, clube off por padrão."""
from __future__ import annotations

import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from barbearia import agenda, atendente, autonomia, db, tenancy  # noqa: E402
from tests.test_bot import AGORA, SABADO, TEL, _login_painel  # noqa: E402


@pytest.fixture(autouse=True)
def _env_autonomia(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "CAMINHO_BANCO", str(tmp_path / "autonomia.db"))
    monkeypatch.setattr(agenda, "agora", lambda: AGORA)
    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    atendente._recentes.clear()
    tenancy.definir_salao(1)
    db.criar_tabelas()


def test_clube_desligado_por_padrao():
    assert autonomia.clube().get("ativo") is False


def test_ia_e_lembrete_defaults_e_persistencia():
    autonomia.salvar_ia({
        "modo": "manual",
        "tom": "direto",
        "conhecimento": "Tem café e estacionamento.",
        "confirmacao": "manual",
    })
    ia = autonomia.ia()
    assert ia["modo"] == "manual" and ia["confirmacao"] == "manual"
    assert "café" in ia["conhecimento"]
    autonomia.salvar_ia({"modo": "automatico", "confirmacao": "automatica"})
    autonomia.salvar_lembrete({"modo": "manual", "antecedencia_min": 15})
    assert autonomia.lembrete()["modo"] == "manual"
    assert autonomia.lembrete()["antecedencia_min"] == 15
    autonomia.salvar_lembrete({"modo": "automatico", "antecedencia_min": 120})


def test_agendar_pode_ficar_pendente(monkeypatch):
    autonomia.salvar_ia({"confirmacao": "manual"})
    r = agenda.agendar(TEL, "Guilherme", SABADO, "16:00", "Corte", "Rafael")
    assert r["status"] == "pendente" and r["aguarda_aprovacao"] is True
    agenda.confirmar_pendente(r["id"])
    ag = agenda.obter_agendamento(r["id"])
    assert ag and ag["status"] == "confirmado"
    autonomia.salvar_ia({"confirmacao": "automatica"})


def test_trocar_horarios_entre_clientes():
    a = agenda.agendar(TEL, "A", SABADO, "09:30", "Corte", "Rafael")
    b = agenda.agendar("5575999990001", "B", SABADO, "10:00", "Barba", "Rafael")
    agenda.trocar_horarios(a["id"], b["id"])
    aa, bb = agenda.obter_agendamento(a["id"]), agenda.obter_agendamento(b["id"])
    assert aa["inicio"].endswith("10:00") and bb["inicio"].endswith("09:30")


def test_painel_configuracoes_e_clube(monkeypatch):
    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    c = TestClient(painel.app)
    _login_painel(c)
    r = c.get("/configuracoes")
    assert r.status_code == 200 and "Automações" in r.text and "Base de conhecimento" in r.text
    assert c.get("/clube", follow_redirects=False).status_code == 303
    autonomia.salvar_clube({"ativo": True})
    try:
        r = c.get("/clube")
        assert r.status_code == 200 and "Clube" in r.text
    finally:
        autonomia.salvar_clube({"ativo": False})
