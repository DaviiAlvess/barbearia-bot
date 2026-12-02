"""QA3 exploratório — confirmar_pendente, remarcar/exceto_ids, dia_todo_vago,
lista de espera, trocar_horarios e double-book.

Roda sem internet; relógio fixo (AGORA = 19/11/2026 10:00).
"""
from __future__ import annotations

import os
import sys
import threading
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from barbearia import agenda, atendente, autonomia, db, ferramentas, tenancy  # noqa: E402
from tests.test_bot import AGORA, SABADO, TEL, _login_painel, _post  # noqa: E402

TEL_B = "5575999990001"
TEL_C = "5575999990002"
TEL_ESPERA = "5575999990099"


@pytest.fixture(autouse=True)
def _env_qa3(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "CAMINHO_BANCO", str(tmp_path / "qa3.db"))
    monkeypatch.setattr(agenda, "agora", lambda: AGORA)
    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    monkeypatch.delenv("TELEFONE_DONO", raising=False)
    atendente._recentes.clear()
    tenancy.definir_salao(1)
    db.criar_tabelas()
    autonomia.salvar_ia({"confirmacao": "automatica"})


def test_confirmar_pendente_ok_quando_slot_livre():
    autonomia.salvar_ia({"confirmacao": "manual"})
    pend = agenda.agendar(TEL, "Ana", SABADO, "11:00", "Corte", "Rafael")
    assert pend["status"] == "pendente"
    r = agenda.confirmar_pendente(pend["id"])
    assert r["ok"] and r["status"] == "confirmado"
    assert agenda.obter_agendamento(pend["id"])["status"] == "confirmado"


def test_confirmar_pendente_rejeita_mesmo_horario_de_outro():
    autonomia.salvar_ia({"confirmacao": "manual"})
    pend = agenda.agendar(TEL, "Pendente", SABADO, "11:00", "Corte", "Rafael")
    with db.conexao() as con:
        con.execute(
            """INSERT INTO agendamentos
               (salao_id, telefone, nome_cliente, barbeiro, servico, preco, inicio, fim, status)
               VALUES (1, ?, 'Outro', 'Rafael', 'Corte', 30, ?, ?, 'confirmado')""",
            (TEL_B, f"{SABADO} 11:00", f"{SABADO} 11:30"),
        )
    with pytest.raises(agenda.ErroAgenda, match="já marcado|Não dá para confirmar"):
        agenda.confirmar_pendente(pend["id"])
    assert agenda.obter_agendamento(pend["id"])["status"] == "pendente"


def test_confirmar_pendente_rejeita_overlap_parcial_outro():
    autonomia.salvar_ia({"confirmacao": "manual"})
    pend = agenda.agendar(TEL, "Pendente", SABADO, "10:30", "Corte", "Rafael")
    with db.conexao() as con:
        con.execute(
            """INSERT INTO agendamentos
               (salao_id, telefone, nome_cliente, barbeiro, servico, preco, inicio, fim, status)
               VALUES (1, ?, 'Outro', 'Rafael', 'Corte + Barba', 55, ?, ?, 'confirmado')""",
            (TEL_B, f"{SABADO} 10:00", f"{SABADO} 11:00"),
        )
    with pytest.raises(agenda.ErroAgenda, match="já marcado|Não dá para confirmar"):
        agenda.confirmar_pendente(pend["id"])


def test_dois_pendentes_mesmo_slot_confirmar_exige_cancelar_um():
    """Estado inconsistente (2 pendentes no slot): confirmar qualquer um falha
    até cancelar o outro — evita double-book."""
    autonomia.salvar_ia({"confirmacao": "manual"})
    a = agenda.agendar(TEL, "A", SABADO, "14:00", "Corte", "Rafael")
    with db.conexao() as con:
        cur = con.execute(
            """INSERT INTO agendamentos
               (salao_id, telefone, nome_cliente, barbeiro, servico, preco, inicio, fim, status)
               VALUES (1, ?, 'B', 'Rafael', 'Corte', 30, ?, ?, 'pendente')""",
            (TEL_B, f"{SABADO} 14:00", f"{SABADO} 14:30"),
        )
        id_b = cur.lastrowid
    with pytest.raises(agenda.ErroAgenda, match="já marcado|Não dá para confirmar"):
        agenda.confirmar_pendente(a["id"])
    with pytest.raises(agenda.ErroAgenda, match="já marcado|Não dá para confirmar"):
        agenda.confirmar_pendente(id_b)
    agenda.cancelar(TEL_B, id_b)
    agenda.confirmar_pendente(a["id"])
    assert agenda.obter_agendamento(a["id"])["status"] == "confirmado"


def test_painel_confirmar_redireciona_erro_em_conflito(monkeypatch):
    import painel

    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    autonomia.salvar_ia({"confirmacao": "manual"})
    pend = agenda.agendar(TEL, "P", SABADO, "14:00", "Corte", "Rafael")
    with db.conexao() as con:
        con.execute(
            """INSERT INTO agendamentos
               (salao_id, telefone, nome_cliente, barbeiro, servico, preco, inicio, fim, status)
               VALUES (1, ?, 'X', 'Rafael', 'Corte', 30, ?, ?, 'confirmado')""",
            (TEL_B, f"{SABADO} 14:00", f"{SABADO} 14:30"),
        )
    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(
        c, "/agenda/confirmar",
        data={"id": str(pend["id"]), "data": SABADO},
        follow_redirects=False,
    )
    assert r.status_code == 303
    loc = r.headers.get("location") or ""
    assert "erro=" in loc
    assert agenda.obter_agendamento(pend["id"])["status"] == "pendente"


def test_agendar_bloqueia_double_book_e_overlap():
    agenda.agendar(TEL, "A", SABADO, "10:00", "Corte + Barba", "Diego")
    with pytest.raises(agenda.ErroAgenda):
        agenda.agendar(TEL_B, "B", SABADO, "10:00", "Barba", "Diego")
    with pytest.raises(agenda.ErroAgenda):
        agenda.agendar(TEL_B, "B", SABADO, "10:30", "Corte", "Diego")


def test_agendar_concorrente_mesmo_slot_so_um_vence():
    results: list[int] = []
    errors: list[str] = []
    lock = threading.Lock()

    def go(i: int) -> None:
        tenancy.definir_salao(1)
        try:
            r = agenda.agendar(f"55757{i:07d}", f"C{i}", SABADO, "10:00", "Corte", "Diego")
            with lock:
                results.append(int(r["id"]))
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(str(exc)[:120])

    threads = [threading.Thread(target=go, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 1
    assert len(errors) == 9
    with db.conexao() as con:
        n = con.execute(
            """SELECT COUNT(*) AS c FROM agendamentos
               WHERE salao_id = 1 AND barbeiro = 'Diego'
                 AND inicio = ? AND status IN ('confirmado', 'pendente')""",
            (f"{SABADO} 10:00",),
        ).fetchone()["c"]
    assert int(n) == 1


def test_remarcar_mesmo_slot_usa_exceto_ids():
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    r = agenda.remarcar(TEL, ag["id"], SABADO, "10:00", "Rafael")
    assert r["ok"]
    assert agenda.obter_agendamento(r["novo"]["id"])["inicio"].endswith("10:00")
    assert agenda.obter_agendamento(ag["id"])["status"] == "cancelado"


def test_remarcar_rejeita_slot_de_terceiro_e_hold_temp():
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    agenda.agendar(TEL_B, "Bia", SABADO, "11:00", "Corte", "Rafael")
    with pytest.raises(agenda.ErroAgenda):
        agenda.remarcar(TEL, ag["id"], SABADO, "11:00", "Rafael")
    db.reservar_horario_temp(
        TEL_C, "Rafael", f"{SABADO} 15:00", f"{SABADO} 15:30", ttl_seg=120,
    )
    with pytest.raises(agenda.ErroAgenda):
        agenda.remarcar(TEL, ag["id"], SABADO, "15:00", "Rafael")


def test_remarcar_preserva_status_confirmado_com_aprovacao_manual():
    autonomia.salvar_ia({"confirmacao": "automatica"})
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Rafael")
    assert ag["status"] == "confirmado"
    autonomia.salvar_ia({"confirmacao": "manual"})
    r = agenda.remarcar(TEL, ag["id"], SABADO, "11:00", "Rafael")
    novo = agenda.obter_agendamento(r["novo"]["id"])
    antigo = agenda.obter_agendamento(ag["id"])
    assert antigo["status"] == "cancelado"
    assert novo["status"] == "confirmado"


def test_remarcar_preserva_pendente_e_avisa_espera():
    autonomia.salvar_ia({"confirmacao": "manual"})
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    agenda.entrar_lista_espera(TEL_ESPERA, SABADO, "Corte", "Diego")
    enviados: list[tuple[str, str]] = []
    r = ferramentas.executar(
        "remarcar_agendamento",
        {"id": ag["id"], "nova_data": SABADO, "nova_hora": "15:00", "barbeiro": "Diego"},
        TEL,
        lambda t, m: enviados.append((t, m)),
    )
    assert r["ok"]
    assert agenda.obter_agendamento(r["novo"]["id"])["status"] == "pendente"
    assert enviados and enviados[0][0] == TEL_ESPERA


def test_dia_todo_vago_true_sem_ocupacao():
    r = agenda.horarios_livres(SABADO, "Corte", "Rafael")
    assert r["dia_todo_vago"] is True
    assert r["total_ocupados"] == 0
    assert r["faixa_livre"]["inicio"] == "08:00"


def test_dia_todo_vago_falso_com_confirmado_pendente_temp_e_volta_apos_cancelar():
    agenda.agendar(TEL, "Ana", SABADO, "09:00", "Corte", "Rafael")
    assert agenda.horarios_livres(SABADO, "Corte", "Rafael")["dia_todo_vago"] is False

    autonomia.salvar_ia({"confirmacao": "manual"})
    pend = agenda.agendar(TEL_B, "Bia", SABADO, "15:00", "Corte", "Diego")
    assert agenda.horarios_livres(SABADO, "Corte", "Diego")["dia_todo_vago"] is False
    agenda.cancelar(TEL_B, pend["id"])
    assert agenda.horarios_livres(SABADO, "Corte", "Diego")["dia_todo_vago"] is True

    db.reservar_horario_temp(
        TEL_C, "Diego", f"{SABADO} 14:00", f"{SABADO} 14:30", ttl_seg=120,
    )
    r = agenda.horarios_livres(SABADO, "Corte", "Diego")
    assert r["dia_todo_vago"] is False
    assert "14:00" not in r["livres_por_barbeiro"]["Diego"]


def test_lista_espera_aviso_apos_cancelar_whatsapp():
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    agenda.entrar_lista_espera(TEL_ESPERA, SABADO, "Corte", "Diego")
    enviados: list[tuple[str, str]] = []
    r = ferramentas.executar(
        "cancelar_agendamento", {"id": ag["id"]}, TEL,
        lambda t, m: enviados.append((t, m)),
    )
    assert r["ok"]
    assert enviados and enviados[0][0] == TEL_ESPERA
    assert agenda.quem_esperava(SABADO, "Diego") == []


def test_lista_espera_nao_marca_avisado_se_envio_falha(monkeypatch):
    import painel

    livres = agenda.horarios_livres(SABADO, "Corte", "Diego")["livres_por_barbeiro"]["Diego"]
    ids = [
        agenda.agendar(f"55758800{i:04d}", f"C{i}", SABADO, hora, "Corte", "Diego")["id"]
        for i, hora in enumerate(livres)
    ]
    assert agenda.horarios_livres(SABADO, "Corte", "Diego")["total_livres"] == 0
    agenda.entrar_lista_espera(TEL_ESPERA, SABADO, "Corte", "Diego")

    def boom(telefone, texto):
        raise RuntimeError("whatsapp down")

    monkeypatch.setattr(painel, "_enviar_whats_cliente", boom)
    c = TestClient(painel.app)
    _login_painel(c)
    r = _post(
        c, "/cancelar", data={"id": ids[0], "data": SABADO}, follow_redirects=False,
    )
    assert r.status_code == 303
    with db.conexao() as con:
        row = con.execute(
            "SELECT avisado FROM lista_espera WHERE telefone = ?", (TEL_ESPERA,),
        ).fetchone()
    assert int(row["avisado"] or 0) == 0
    assert any(p["telefone"] == TEL_ESPERA for p in agenda.quem_esperava(SABADO, "Diego"))


def test_lista_espera_null_barbeiro_recebe_aviso():
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    agenda.entrar_lista_espera(TEL_ESPERA, SABADO, "Corte", None)
    enviados: list[tuple[str, str]] = []
    ferramentas.executar(
        "cancelar_agendamento", {"id": ag["id"]}, TEL,
        lambda t, m: enviados.append((t, m)),
    )
    assert any(t == TEL_ESPERA for t, _ in enviados)


def test_lista_espera_permite_entrada_duplicada_hoje():
    """Gap P2 documentado: mesmo telefone pode entrar 2× e receber 2 avisos."""
    agenda.entrar_lista_espera(TEL_ESPERA, SABADO, "Corte", "Diego")
    agenda.entrar_lista_espera(TEL_ESPERA, SABADO, "Corte", "Diego")
    d = datetime.strptime(SABADO, "%Y-%m-%d").date()
    assert len(agenda.lista_espera_do_dia(d)) == 2
    ag = agenda.agendar(TEL, "Ana", SABADO, "10:00", "Corte", "Diego")
    enviados: list[tuple[str, str]] = []
    ferramentas.executar(
        "cancelar_agendamento", {"id": ag["id"]}, TEL,
        lambda t, m: enviados.append((t, m)),
    )
    assert sum(1 for t, _ in enviados if t == TEL_ESPERA) == 2


def test_trocar_horarios_ok_recalcula_fim_e_preserva_status():
    autonomia.salvar_ia({"confirmacao": "manual"})
    a = agenda.agendar(TEL, "A", SABADO, "09:30", "Corte", "Rafael")
    autonomia.salvar_ia({"confirmacao": "automatica"})
    b = agenda.agendar(TEL_B, "B", SABADO, "10:00", "Barba", "Rafael")
    mins_a = agenda._minutos_do_servico("Corte")
    agenda.trocar_horarios(a["id"], b["id"])
    aa, bb = agenda.obter_agendamento(a["id"]), agenda.obter_agendamento(b["id"])
    assert aa["inicio"].endswith("10:00") and bb["inicio"].endswith("09:30")
    assert aa["status"] == "pendente" and bb["status"] == "confirmado"
    assert datetime.strptime(aa["fim"], agenda.FMT) == (
        datetime.strptime(aa["inicio"], agenda.FMT) + timedelta(minutes=mins_a)
    )


def test_trocar_horarios_rejeita_cruzamento_e_terceiro():
    barba = agenda.agendar(TEL, "B", SABADO, "10:00", "Barba", "Rafael")
    longo = agenda.agendar(TEL_B, "C", SABADO, "10:30", "Corte + Barba", "Rafael")
    with pytest.raises(agenda.ErroAgenda, match="cruzam|não cabe"):
        agenda.trocar_horarios(barba["id"], longo["id"])

    a = agenda.agendar(TEL_C, "A", SABADO, "09:00", "Corte", "Diego")
    b = agenda.agendar("5575999990003", "B", SABADO, "10:00", "Corte + Barba", "Diego")
    agenda.agendar("5575999990004", "C", SABADO, "09:30", "Corte", "Diego")
    with pytest.raises(agenda.ErroAgenda):
        agenda.trocar_horarios(a["id"], b["id"])
    assert agenda.obter_agendamento(a["id"])["inicio"].endswith("09:00")
