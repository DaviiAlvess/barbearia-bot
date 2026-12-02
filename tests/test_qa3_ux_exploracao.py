"""Exploração UX P0 (QA3): Agenda, nav, WhatsApp 5min/connecting, PWA, CSRF, papéis.

Gera evidências dos achados via TestClient/HTML.
Rodar: pytest tests/test_qa3_ux_exploracao.py -q -s
"""
from __future__ import annotations

import os
import re
import sys
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from barbearia import agenda, atendente, db, tenancy  # noqa: E402
from tests.test_bot import SABADO, TEL, _login_painel, _post  # noqa: E402

ACHADOS: list[dict] = []


def _achado(sev: str, titulo: str, **extra):
    ACHADOS.append({"sev": sev, "titulo": titulo, **extra})


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    from tests.test_bot import AGORA

    monkeypatch.setattr(db, "CAMINHO_BANCO", str(tmp_path / "qa3_ux.db"))
    monkeypatch.setattr(agenda, "agora", lambda: AGORA)
    monkeypatch.setenv("PAINEL_SENHA", "s3nha")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_SENHA", "admin123")
    atendente._recentes.clear()
    tenancy.definir_salao(1)
    db.criar_tabelas()


class _FormCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms: list[dict] = []
        self._cur = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._cur = {
                "method": (a.get("method") or "get").lower(),
                "action": a.get("action") or "",
                "inputs": [],
            }
            self.forms.append(self._cur)
        elif tag == "input" and self._cur is not None:
            self._cur["inputs"].append({
                "name": a.get("name") or "",
                "type": (a.get("type") or "text").lower(),
                "value": a.get("value") or "",
            })


def _forms(html: str) -> list[dict]:
    p = _FormCollector()
    p.feed(html)
    return p.forms


def test_exp_whatsapp_copy_5min_e_connecting(monkeypatch):
    import painel
    from barbearia import evolution as evo

    c = TestClient(painel.app)
    _login_painel(c)

    monkeypatch.setattr(
        evo, "status_para_painel",
        lambda instance=None: {
            "conectado": False, "temQr": True, "idadeQrSegundos": 42,
            "estado": "connecting", "instance": "salao-1",
        },
    )
    monkeypatch.setattr(evo, "qr_png_bytes", lambda instance=None: b"\x89PNG\r\n\x1a\nfake")
    r = c.get("/whatsapp")
    assert r.status_code == 200
    assert "5 minutos" in r.text
    assert "Gerar QR novo" in r.text

    monkeypatch.setattr(
        evo, "status_para_painel",
        lambda instance=None: {
            "conectado": False, "temQr": False, "estado": "connecting",
            "instance": "salao-1", "idadeQrSegundos": None,
        },
    )
    r2 = c.get("/whatsapp")
    assert r2.status_code == 200
    txt = r2.text
    tem_aguardando = "Aguardando o QR" in txt
    menciona_connecting = ("connecting" in txt.lower()) or ("conectando" in txt.lower())
    if tem_aguardando and not menciona_connecting:
        _achado(
            "P0",
            "WhatsApp em connecting sem QR mostra 'Aguardando o QR' genérico",
            esperado=(
                "Mensagem específica de pairing: sessão connecting; "
                "use Gerar QR novo se o código não aparecer"
            ),
            observado=(
                "Texto 'Aguardando o QR… a Evolution ainda está gerando.' "
                "sem citar connecting; refresh não traz QR (cache vazio + no connect)"
            ),
            evidencia="GET /whatsapp com temQr=False estado=connecting",
        )
    assert tem_aguardando
    assert not menciona_connecting


def test_exp_nav_pwa_dono_vs_barbeiro(monkeypatch):
    import painel

    dono = TestClient(painel.app)
    _login_painel(dono)
    home = dono.get("/").text

    assert 'class="nav-bottom"' in home
    assert 'id="nav-toggle"' in home
    assert 'aria-label="Menu do salão"' in home
    assert 'rel="manifest"' in home
    assert "/sw.js" in home
    assert 'name="viewport"' in home
    assert "install-tip" in home

    for label in ("Agenda", "Estoque", "WhatsApp", "Perfil"):
        assert label in home
    for g in ("Dia a dia", "Casa", "Conexões", "Autonomia", "Conta"):
        assert g in home

    man = dono.get("/static/manifest.webmanifest")
    assert man.status_code == 200
    assert "Agendbarber" in man.text
    sw = dono.get("/sw.js")
    assert sw.status_code == 200
    assert "agendbarber-shell" in sw.text

    for path in (
        "/static/icons/icon-192.png",
        "/static/icons/icon-512.png",
        "/static/icons/icon-192-maskable.png",
        "/static/icons/icon-512-maskable.png",
        "/static/icons/apple-touch-icon.png",
    ):
        assert dono.get(path).status_code == 200, path

    _post(dono, "/profissionais/acesso", data={
        "barbeiro_nome": "Rafael", "username": "rafa", "senha": "rafa12",
    })
    barb = TestClient(painel.app)
    _post(barb, "/login", data={"username": "rafa", "senha": "rafa12", "next": "/"},
          follow_redirects=False)
    bh = barb.get("/").text
    assert 'aria-label="Menu do barbeiro"' in bh
    assert 'id="install-tip"' not in bh and "id=install-tip" not in bh
    assert 'href="/estoque"' not in bh
    assert 'href="/whatsapp"' not in bh
    assert 'href="/salao"' not in bh
    assert 'href="/bloqueios"' in bh
    assert 'href="/sair"' in bh
    assert "Rafael" in bh

    for path in (
        "/whatsapp", "/estoque", "/salao", "/configuracoes", "/integracoes",
        "/servicos", "/despesas", "/avaliacoes", "/clube", "/sem-chat",
    ):
        r = barb.get(path, follow_redirects=False)
        assert r.status_code == 403, f"barbeiro acessou {path}: {r.status_code}"


def test_exp_csrf_forms_html_e_middleware(monkeypatch):
    import painel
    from barbearia import evolution as evo

    c = TestClient(painel.app)
    _login_painel(c)

    monkeypatch.setattr(
        evo, "status_para_painel",
        lambda instance=None: {"conectado": True, "temQr": False, "numero": "5575999990000"},
    )
    monkeypatch.setattr(evo, "numero_conectado", lambda instance=None: "5575999990000")

    pages = [
        "/", f"/?data={SABADO}", "/bloqueios", "/salao", "/profissionais",
        "/servicos", "/estoque", "/despesas", "/configuracoes", "/whatsapp",
        "/integracoes", "/sem-chat",
    ]
    forms_sem_csrf_hidden: list[tuple[str, str]] = []
    for path in pages:
        r = c.get(path)
        assert r.status_code == 200, path
        assert 'name="csrf-token"' in r.text, f"meta CSRF ausente em {path}"
        for f in _forms(r.text):
            if f["method"] != "post":
                continue
            names = {i["name"] for i in f["inputs"]}
            if "csrf_token" not in names:
                forms_sem_csrf_hidden.append((path, f["action"]))

    if forms_sem_csrf_hidden:
        _achado(
            "P2",
            "Forms POST no HTML não trazem csrf_token hidden (só meta+JS)",
            esperado="Hidden csrf_token server-side OU documentar dependência de JS",
            observado=f"{len(forms_sem_csrf_hidden)} forms POST sem hidden em páginas exploradas",
            amostra=forms_sem_csrf_hidden[:8],
            evidencia="Parser HTML das páginas logadas do dono",
        )

    r = c.post("/salao", data={
        "nome": "Hack", "endereco": "x", "telefone_dono": "5575999990000",
    }, follow_redirects=False)
    assert r.status_code == 403
    assert "text/html" in r.headers.get("content-type", "")

    tok = c.cookies.get(painel.COOKIE_CSRF)
    r = c.post(
        "/salao",
        data={
            "nome": "Hack2", "endereco": "x", "telefone_dono": "5575999990000",
            "csrf_token": tok,
        },
        headers={"Origin": "https://evil.example"},
        follow_redirects=False,
    )
    assert r.status_code == 403


def test_exp_agenda_barbeiro_ve_tudo_mas_age_so_no_proprio(monkeypatch):
    import painel

    dono = TestClient(painel.app)
    _login_painel(dono)
    _post(dono, "/profissionais/acesso", data={
        "barbeiro_nome": "Rafael", "username": "rafa", "senha": "rafa12",
    })

    a_rafa = agenda.agendar(TEL, "Cli Rafa", SABADO, "09:00", "Corte", "Rafael")
    a_diego = agenda.agendar("5575999888000", "Cli Diego", SABADO, "10:00", "Corte", "Diego")

    barb = TestClient(painel.app)
    _post(barb, "/login", data={"username": "rafa", "senha": "rafa12", "next": "/"},
          follow_redirects=False)
    html = barb.get(f"/?data={SABADO}").text

    assert "Cli Rafa" in html and "Cli Diego" in html
    assert f'name=id value={a_rafa["id"]}' in html
    assert f'name=id value={a_diego["id"]}' not in html
    assert "Trocar dois horários" not in html

    # Privacidade: agenda completa é intencional; telefone de cliente alheio é sensível
    if "5575999888000" in html and "Cli Diego" in html:
        _achado(
            "P1",
            "Barbeiro vê WhatsApp de clientes de outros profissionais",
            esperado=(
                "Mostrar só nome/horário alheio, ou mascarar telefone "
                "de cards que não são do próprio barbeiro"
            ),
            observado="Card de Cli Diego (Diego) inclui telefone 5575999888000 para Rafael",
            evidencia="GET /?data=SABADO como barbeiro; HTML do card alheio",
        )

    m = re.search(r"Resultado do dia.*?<strong>R\$\s*([0-9.,]+)</strong>", html, re.S)
    assert m, "métrica Resultado do dia ausente"
    valor = float(m.group(1).replace(",", "."))
    precos = [float(a_rafa.get("preco") or 0), float(a_diego.get("preco") or 0)]
    if valor >= sum(precos) - 0.01:
        _achado(
            "P1",
            "Barbeiro vê 'Resultado do dia' com faturamento de toda a casa",
            esperado=(
                "Métricas do barbeiro só dos próprios atendimentos, "
                "ou rótulo explícito 'casa toda'"
            ),
            observado=f"Resultado do dia = R$ {valor:.2f} (soma Rafa+Diego={sum(precos):.2f})",
            evidencia="GET /?data=SABADO como barbeiro Rafael com 2 agendamentos",
        )

    for path in (
        "/cancelar", "/agenda/confirmar", "/agenda/lembrete",
        "/agenda/chamar-proximo", "/agenda/avisar-atraso", "/agenda/falta",
    ):
        r = _post(barb, path, data={"id": str(a_diego["id"]), "data": SABADO},
                  follow_redirects=False)
        assert r.status_code == 403, f"{path} deveria 403, veio {r.status_code}"

    r = _post(barb, "/agenda/trocar", data={
        "id_a": str(a_rafa["id"]), "id_b": str(a_diego["id"]), "data": SABADO,
    }, follow_redirects=False)
    assert r.status_code == 403


def test_exp_agenda_dono_mobile_estrutura():
    import painel

    c = TestClient(painel.app)
    _login_painel(c)
    agenda.agendar(TEL, "Ana", SABADO, "09:00", "Corte", "Rafael")
    r = c.get(f"/?data={SABADO}")
    html = r.text
    assert "agenda-dia" in html
    assert "agenda-acoes-card" in html
    assert "Marcar horário" in html
    assert "Agenda da casa" in html
    assert "nav-bottom" in painel.ESTILO
    assert "safe-area-inset-bottom" in painel.ESTILO
    assert "viewport-fit=cover" in html


def test_exp_whatsapp_barbeiro_403_e_dono_desconectar_csrf(monkeypatch):
    import painel
    from barbearia import evolution as evo

    monkeypatch.setattr(
        evo, "status_para_painel",
        lambda instance=None: {"conectado": True, "temQr": False, "numero": "1"},
    )
    monkeypatch.setattr(evo, "numero_conectado", lambda instance=None: "1")
    monkeypatch.setattr(evo, "logout", lambda instance=None: None)
    monkeypatch.setattr(evo, "conectar", lambda instance=None: {})

    dono = TestClient(painel.app)
    _login_painel(dono)
    _post(dono, "/profissionais/acesso", data={
        "barbeiro_nome": "Rafael", "username": "rafa", "senha": "rafa12",
    })
    wa = dono.get("/whatsapp").text
    assert "Desconectar celular" in wa
    forms = [f for f in _forms(wa) if "desconectar" in f["action"]]
    assert forms
    assert "csrf_token" not in {i["name"] for i in forms[0]["inputs"]}

    barb = TestClient(painel.app)
    _post(barb, "/login", data={"username": "rafa", "senha": "rafa12", "next": "/"},
          follow_redirects=False)
    assert barb.get("/whatsapp", follow_redirects=False).status_code == 403
    assert _post(barb, "/whatsapp/desconectar", follow_redirects=False).status_code == 403


def test_exp_relatorio_final():
    print("\n===== ACHADOS QA3 UX =====")
    for a in sorted(ACHADOS, key=lambda x: x["sev"]):
        print(f"[{a['sev']}] {a['titulo']}")
        for k, v in a.items():
            if k in ("sev", "titulo"):
                continue
            print(f"  {k}: {v}")
    print(f"Total: {len(ACHADOS)}")
    assert True
