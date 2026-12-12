"""Banco de dados SQLite multi-salão: clientes, agendamentos, conversas, lista de espera,
bloqueios, configurações, salões e usuários. Tudo de negócio é filtrado por salao_id."""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from barbearia import tenancy

log = logging.getLogger("db")

CAMINHO_BANCO = os.getenv("BANCO", "barbearia.db")


def brl(valor) -> str:
    """R$ no padrão brasileiro: 1234.5 → 'R$ 1.234,50'."""
    try:
        v = float(valor or 0)
    except (TypeError, ValueError):
        v = 0.0
    txt = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {txt}"

_DDL_CLIENTES = """CREATE TABLE IF NOT EXISTS clientes (
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    nome TEXT,
    barbeiro_preferido TEXT,
    observacoes TEXT,
    aceita_mensagens INTEGER NOT NULL DEFAULT 1,   -- 0 = não quer lembretes/avisos
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (salao_id, telefone)
)"""

_DDL_CONVERSAS = """CREATE TABLE IF NOT EXISTS conversas (
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    historico TEXT NOT NULL DEFAULT '[]',
    atualizado_em REAL NOT NULL,
    humano_ate REAL NOT NULL DEFAULT 0,  -- bot pausado até esse horário (atendente humano)
    avisos TEXT NOT NULL DEFAULT '[]',   -- mensagens que o bot mandou por conta própria
    followup_em REAL NOT NULL DEFAULT 0, -- último toque de conversa esquecida
    wa_numero TEXT NOT NULL DEFAULT '', -- número do aparelho (QR) desta conversa
    PRIMARY KEY (salao_id, telefone)
)"""

_DDL_CONFIGURACOES = """CREATE TABLE IF NOT EXISTS configuracoes (
    salao_id INTEGER NOT NULL,
    chave TEXT NOT NULL,
    valor TEXT NOT NULL,
    PRIMARY KEY (salao_id, chave)
)"""

ESQUEMA = f"""
CREATE TABLE IF NOT EXISTS saloes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    endereco TEXT NOT NULL DEFAULT '',
    telefone_dono TEXT NOT NULL DEFAULT '',
    ativo INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL,              -- admin | dono | barbeiro
    salao_id INTEGER,                 -- NULL = admin global
    barbeiro_nome TEXT,               -- nome do profissional (papel barbeiro)
    ativo INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (salao_id) REFERENCES saloes(id)
);

{_DDL_CLIENTES};

CREATE TABLE IF NOT EXISTS agendamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL DEFAULT 1,
    telefone TEXT NOT NULL,
    nome_cliente TEXT,
    barbeiro TEXT NOT NULL,
    servico TEXT NOT NULL,
    preco REAL,
    inicio TEXT NOT NULL,   -- 'AAAA-MM-DD HH:MM'
    fim TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmado',  -- confirmado | pendente | cancelado | falta
    lembrete_vespera INTEGER NOT NULL DEFAULT 0,
    lembrete_proximo INTEGER NOT NULL DEFAULT 0,
    pedido_avaliacao INTEGER NOT NULL DEFAULT 0,
    nota INTEGER,
    comentario TEXT,
    observacoes TEXT,
    faltas_cliente INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_ag_salao_barbeiro_inicio ON agendamentos (salao_id, barbeiro, inicio);
CREATE INDEX IF NOT EXISTS idx_ag_salao_telefone ON agendamentos (salao_id, telefone);

{_DDL_CONVERSAS};

CREATE TABLE IF NOT EXISTS rascunhos (
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    dados TEXT NOT NULL DEFAULT '{{}}',
    expira REAL NOT NULL,
    PRIMARY KEY (salao_id, telefone)
);

CREATE TABLE IF NOT EXISTS campanhas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    token TEXT NOT NULL UNIQUE,
    tipo TEXT NOT NULL DEFAULT 'outro',
    titulo TEXT NOT NULL,
    mensagem TEXT NOT NULL DEFAULT '',
    data_ini TEXT NOT NULL,
    data_fim TEXT NOT NULL,
    hora_ini TEXT NOT NULL DEFAULT '',
    hora_fim TEXT NOT NULL DEFAULT '',
    ativa INTEGER NOT NULL DEFAULT 1,
    enviada_em TEXT,
    total_enviados INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_campanhas_salao ON campanhas (salao_id, id);

CREATE TABLE IF NOT EXISTS campanha_envios (
    campanha_id INTEGER NOT NULL,
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    enviado_em REAL NOT NULL,
    PRIMARY KEY (campanha_id, telefone)
);

CREATE TABLE IF NOT EXISTS mensagens_recebidas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    texto TEXT NOT NULL,
    wa_id TEXT NOT NULL DEFAULT '',
    ts_msg REAL NOT NULL,           -- hora em que o cliente mandou
    estado TEXT NOT NULL DEFAULT 'pendente',  -- pendente | respondida | antiga | falhou
    criado_em REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recebidas ON mensagens_recebidas (salao_id, estado, ts_msg);
CREATE UNIQUE INDEX IF NOT EXISTS uq_recebidas_wa ON mensagens_recebidas (salao_id, wa_id) WHERE wa_id != '';

CREATE TABLE IF NOT EXISTS wa_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    estado TEXT NOT NULL,
    motivo TEXT NOT NULL DEFAULT '',
    detalhe TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wa_ev ON wa_eventos (salao_id, id);

CREATE TABLE IF NOT EXISTS sinalizacoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL DEFAULT 1,
    telefone TEXT NOT NULL DEFAULT '',
    motivo TEXT NOT NULL,
    trecho TEXT NOT NULL DEFAULT '',
    visto INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_sinal_salao ON sinalizacoes (salao_id, visto, id);

CREATE TABLE IF NOT EXISTS lista_espera (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL DEFAULT 1,
    telefone TEXT NOT NULL,
    data TEXT NOT NULL,          -- AAAA-MM-DD
    servico TEXT NOT NULL,
    barbeiro TEXT,
    avisado INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bloqueios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL DEFAULT 1,
    data TEXT NOT NULL,          -- AAAA-MM-DD
    barbeiro TEXT,               -- NULL = barbearia inteira fechada
    motivo TEXT
);
CREATE INDEX IF NOT EXISTS idx_bloqueios_salao_data ON bloqueios (salao_id, data);

CREATE TABLE IF NOT EXISTS despesas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    data TEXT NOT NULL,
    descricao TEXT NOT NULL,
    valor REAL NOT NULL,
    categoria TEXT NOT NULL DEFAULT '',
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_despesas_salao_data ON despesas (salao_id, data);

CREATE TABLE IF NOT EXISTS estoque (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    nome TEXT NOT NULL,
    quantidade REAL NOT NULL DEFAULT 0,
    unidade TEXT NOT NULL DEFAULT 'un',
    minimo REAL NOT NULL DEFAULT 0,
    observacao TEXT NOT NULL DEFAULT '',
    atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_estoque_salao_nome ON estoque (salao_id, nome);

-- Outbox: mensagens que falharam no WhatsApp e precisam ser reenviadas
CREATE TABLE IF NOT EXISTS fila_envio (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    texto TEXT NOT NULL,
    instance TEXT NOT NULL DEFAULT '',
    wa_numero TEXT NOT NULL DEFAULT '', -- aparelho conectado quando a msg entrou na fila
    tentativas INTEGER NOT NULL DEFAULT 0,
    proximo_em REAL NOT NULL DEFAULT 0,
    ultimo_erro TEXT NOT NULL DEFAULT '',
    criado_em REAL NOT NULL,
    enviado_em REAL
);
CREATE INDEX IF NOT EXISTS idx_fila_envio_pendente
    ON fila_envio (salao_id, enviado_em, proximo_em);

{_DDL_CONFIGURACOES};

CREATE TABLE IF NOT EXISTS reservas_temp (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    barbeiro TEXT NOT NULL,
    inicio TEXT NOT NULL,
    fim TEXT NOT NULL,
    expira_em REAL NOT NULL,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_reservas_temp_salao_exp
    ON reservas_temp (salao_id, expira_em);

CREATE TABLE IF NOT EXISTS clube_planos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    nome TEXT NOT NULL,
    valor_mensal REAL NOT NULL,
    beneficios TEXT NOT NULL DEFAULT '',
    dia_cobranca INTEGER NOT NULL DEFAULT 10,
    ativo INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS clube_membros (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    telefone TEXT NOT NULL,
    nome TEXT,
    plano_id INTEGER NOT NULL,
    valor REAL NOT NULL,
    dia_cobranca INTEGER NOT NULL,
    inicio TEXT NOT NULL,
    proximo_vencimento TEXT NOT NULL,
    status_pagamento TEXT NOT NULL DEFAULT 'em_dia',
    ativo INTEGER NOT NULL DEFAULT 1,
    ultima_cobranca_em TEXT,
    FOREIGN KEY (plano_id) REFERENCES clube_planos(id)
);
CREATE INDEX IF NOT EXISTS idx_clube_membros_salao ON clube_membros (salao_id, ativo);

CREATE TABLE IF NOT EXISTS clube_pagamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salao_id INTEGER NOT NULL,
    membro_id INTEGER NOT NULL,
    competencia TEXT NOT NULL,
    valor REAL NOT NULL,
    pago_em TEXT,
    cobranca_enviada INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

# colunas adicionadas depois da primeira versão (para quem já tem o banco criado)
MIGRACOES = {
    "campanhas": {
        "hora_ini": "TEXT NOT NULL DEFAULT ''",  # janela especial (feriado); vazio = horário normal
        "hora_fim": "TEXT NOT NULL DEFAULT ''",
    },
    "conversas": {
        "avisos": "TEXT NOT NULL DEFAULT '[]'",
        "followup_em": "REAL NOT NULL DEFAULT 0",  # último toque de conversa esquecida
        "wa_numero": "TEXT NOT NULL DEFAULT ''",  # aparelho QR desta conversa
    },
    "fila_envio": {
        "wa_numero": "TEXT NOT NULL DEFAULT ''",
    },
    "clientes": {
        "aceita_mensagens": "INTEGER NOT NULL DEFAULT 1",
        "faltas": "INTEGER NOT NULL DEFAULT 0",
        "ultimo_resgate_em": "TEXT",
    },
    "agendamentos": {"lembrete_vespera": "INTEGER NOT NULL DEFAULT 0",
                     "lembrete_proximo": "INTEGER NOT NULL DEFAULT 0",
                     "pedido_avaliacao": "INTEGER NOT NULL DEFAULT 0",
                     "nota": "INTEGER", "comentario": "TEXT",
                     "google_event_id": "TEXT",
                     "observacoes": "TEXT",
                     "finalizado_em": "TEXT",
                     # veio | faltou | nao_atendido — NULL = ainda ninguém confirmou
                     "presenca": "TEXT", "presenca_origem": "TEXT",
                     # de onde veio a marcação: '' (bot/painel) | 'campanha' (link público)
                     "origem": "TEXT NOT NULL DEFAULT ''"},
    "saloes": {
        "gemini_api_key": "TEXT NOT NULL DEFAULT ''",
        "evolution_instance": "TEXT NOT NULL DEFAULT ''",
    },
    "usuarios": {
        "barbeiro_nome": "TEXT",
    },
    "bloqueios": {
        "hora_inicio": "TEXT",  # NULL = dia inteiro; HH:MM = faixa
        "hora_fim": "TEXT",
    },
}

# tabelas com PK composta (salao_id, ...): banco antigo precisa ser recriado
_RECRIAR_COM_SALAO = {
    "clientes": _DDL_CLIENTES,
    "conversas": _DDL_CONVERSAS,
    "configuracoes": _DDL_CONFIGURACOES,
}
# tabelas com id próprio: basta a coluna nova (dados antigos = salão 1)
_ADICIONAR_SALAO = ("agendamentos", "lista_espera", "bloqueios")


def _sid() -> int:
    return int(tenancy.salao_id())


def _tabelas(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _colunas(con: sqlite3.Connection, tabela: str) -> list[str]:
    return [r[1] for r in con.execute(f"PRAGMA table_info({tabela})")]


def _precisa_migrar_salao(con: sqlite3.Connection) -> bool:
    tabelas = _tabelas(con)
    alvo = [*_RECRIAR_COM_SALAO, *_ADICIONAR_SALAO]
    return any(t in tabelas and "salao_id" not in _colunas(con, t) for t in alvo)


def _backup_antes_de_migrar(con: sqlite3.Connection) -> None:
    if CAMINHO_BANCO == ":memory:":
        return
    destino = f"{CAMINHO_BANCO}.pre-multisalao.bak"
    if os.path.exists(destino):
        return
    copia = sqlite3.connect(destino)
    try:
        con.backup(copia)
    finally:
        copia.close()
    log.warning("Backup do banco antes da migração multi-salão: %s", destino)


def _garantir_salao_id(con: sqlite3.Connection) -> None:
    """Banco de antes do multi-salão: tudo que já existe vira do salão 1 (em uma transação só)."""
    if not _precisa_migrar_salao(con):
        return
    _backup_antes_de_migrar(con)
    con.execute("BEGIN IMMEDIATE")
    try:
        tabelas = _tabelas(con)
        for tabela, ddl in _RECRIAR_COM_SALAO.items():
            if tabela not in tabelas or "salao_id" in _colunas(con, tabela):
                continue
            antiga = f"{tabela}__old"
            con.execute(f"ALTER TABLE {tabela} RENAME TO {antiga}")
            con.execute(ddl)
            novas = [c for c in _colunas(con, tabela) if c != "salao_id"]
            comuns = [c for c in novas if c in set(_colunas(con, antiga))]
            lista = ", ".join(comuns)
            con.execute(f"INSERT INTO {tabela} (salao_id, {lista}) SELECT 1, {lista} FROM {antiga}")
            con.execute(f"DROP TABLE {antiga}")
        for tabela in _ADICIONAR_SALAO:
            if tabela in _tabelas(con) and "salao_id" not in _colunas(con, tabela):
                con.execute(f"ALTER TABLE {tabela} ADD COLUMN salao_id INTEGER NOT NULL DEFAULT 1")
        con.commit()
    except Exception:
        con.rollback()
        raise
    log.warning("Banco migrado para multi-salão: dados existentes ficaram no salão 1")


def _salao_exemplo() -> bool:
    """Só o salão 1 (instalação original) herda os exemplos do config.py / .env.

    Salão novo começa vazio: senão o bot dele oferecia 'Rafael, Diego, Thiago',
    os preços e o endereço de exemplo para cliente de verdade."""
    try:
        return _sid() == 1
    except Exception:  # noqa: BLE001
        return True


@contextmanager
def conexao(imediata: bool = False) -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(CAMINHO_BANCO, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 15000")
    try:
        if imediata:
            # trava escrita: evita dois clientes pegarem o mesmo horário ao mesmo tempo
            con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def criar_tabelas() -> None:
    if CAMINHO_BANCO != ":memory:":
        # WAL: leitura não espera escrita — vários salões mexendo ao mesmo tempo
        with contextlib.suppress(Exception), sqlite3.connect(CAMINHO_BANCO, timeout=15) as c:
            c.execute("PRAGMA journal_mode = WAL")
    with conexao() as con:
        # banco antigo: migrar para salao_id antes do CREATE IF NOT EXISTS (que já espera a coluna)
        _garantir_salao_id(con)
        con.executescript(ESQUEMA)
        for tabela, colunas in MIGRACOES.items():
            existentes = set(_colunas(con, tabela))
            for nome, tipo in colunas.items():
                if nome not in existentes:
                    con.execute(f"ALTER TABLE {tabela} ADD COLUMN {nome} {tipo}")
        # uma Evolution instance por salão (ignora string vazia)
        with contextlib.suppress(Exception):
            con.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS uq_saloes_evolution_instance
                   ON saloes (lower(evolution_instance))
                   WHERE evolution_instance IS NOT NULL
                     AND trim(evolution_instance) != ''"""
            )
    from barbearia import contas
    contas.garantir_plataforma()


# ---------- clientes ----------
def obter_cliente(telefone: str) -> dict[str, Any] | None:
    with conexao() as con:
        row = con.execute("SELECT * FROM clientes WHERE salao_id = ? AND telefone = ?",
                          (_sid(), telefone)).fetchone()
        return dict(row) if row else None


def salvar_cliente(telefone: str, nome: str | None = None, barbeiro_preferido: str | None = None,
                   observacoes: str | None = None) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute("INSERT OR IGNORE INTO clientes (salao_id, telefone) VALUES (?, ?)", (sid, telefone))
        for campo, valor in (("nome", nome), ("barbeiro_preferido", barbeiro_preferido),
                             ("observacoes", observacoes)):
            if valor:
                con.execute(f"UPDATE clientes SET {campo} = ? WHERE salao_id = ? AND telefone = ?",
                            (valor, sid, telefone))


def definir_aceita_mensagens(telefone: str, aceita: bool) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute("INSERT OR IGNORE INTO clientes (salao_id, telefone) VALUES (?, ?)", (sid, telefone))
        con.execute("UPDATE clientes SET aceita_mensagens = ? WHERE salao_id = ? AND telefone = ?",
                    (1 if aceita else 0, sid, telefone))


def aceita_mensagens(telefone: str) -> bool:
    cliente = obter_cliente(telefone)
    return cliente is None or bool(cliente.get("aceita_mensagens", 1))


def ultimo_atendimento(telefone: str) -> dict[str, Any] | None:
    with conexao() as con:
        row = con.execute(
            """SELECT servico, barbeiro, inicio FROM agendamentos
               WHERE salao_id = ? AND telefone = ? AND status = 'confirmado'
               ORDER BY inicio DESC LIMIT 1""",
            (_sid(), telefone),
        ).fetchone()
        return dict(row) if row else None


# ---------- conversas ----------
def carregar_conversa(telefone: str) -> tuple[list[dict], float, float]:
    with conexao() as con:
        row = con.execute("SELECT * FROM conversas WHERE salao_id = ? AND telefone = ?",
                          (_sid(), telefone)).fetchone()
        if not row:
            return [], 0.0, 0.0
        return json.loads(row["historico"]), row["atualizado_em"], row["humano_ate"]


def salvar_conversa(telefone: str, historico: list[dict], agora: float) -> None:
    with conexao() as con:
        con.execute(
            """INSERT INTO conversas (salao_id, telefone, historico, atualizado_em) VALUES (?, ?, ?, ?)
               ON CONFLICT(salao_id, telefone) DO UPDATE SET historico = excluded.historico,
                                                             atualizado_em = excluded.atualizado_em""",
            (_sid(), telefone, json.dumps(historico, ensure_ascii=False), agora),
        )


def marcar_wa_conversa(telefone: str, wa_numero: str) -> None:
    """Grava o aparelho (QR) em que esta conversa está rodando."""
    wa = normalizar_telefone(wa_numero)
    if not telefone or not wa:
        return
    sid = _sid()
    with conexao() as con:
        con.execute(
            """INSERT INTO conversas (salao_id, telefone, historico, atualizado_em, wa_numero)
               VALUES (?, ?, '[]', 0, ?)
               ON CONFLICT(salao_id, telefone) DO UPDATE SET wa_numero = excluded.wa_numero""",
            (sid, telefone, wa),
        )


def wa_numero_conversa(telefone: str) -> str:
    with conexao() as con:
        row = con.execute(
            "SELECT wa_numero FROM conversas WHERE salao_id = ? AND telefone = ?",
            (_sid(), telefone),
        ).fetchone()
    return normalizar_telefone((row["wa_numero"] if row else "") or "")


def wa_conectado_salvo() -> str:
    return normalizar_telefone(obter_config("wa_numero_conectado") or "")


def salvar_wa_conectado(wa_numero: str) -> str:
    wa = normalizar_telefone(wa_numero)
    if wa:
        salvar_config("wa_numero_conectado", wa)
    return wa


def guardar_aviso(telefone: str, texto: str) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute("INSERT OR IGNORE INTO conversas (salao_id, telefone, atualizado_em) VALUES (?, ?, 0)",
                    (sid, telefone))
        row = con.execute("SELECT avisos FROM conversas WHERE salao_id = ? AND telefone = ?",
                          (sid, telefone)).fetchone()
        avisos = (json.loads(row["avisos"]) + [texto])[-3:]
        con.execute("UPDATE conversas SET avisos = ? WHERE salao_id = ? AND telefone = ?",
                    (json.dumps(avisos, ensure_ascii=False), sid, telefone))


def pegar_avisos(telefone: str) -> list[str]:
    """Devolve e limpa os avisos enviados desde a última resposta do cliente."""
    sid = _sid()
    with conexao() as con:
        row = con.execute("SELECT avisos FROM conversas WHERE salao_id = ? AND telefone = ?",
                          (sid, telefone)).fetchone()
        if not row:
            return []
        con.execute("UPDATE conversas SET avisos = '[]' WHERE salao_id = ? AND telefone = ?", (sid, telefone))
        return json.loads(row["avisos"])


def pausar_bot(telefone: str, ate: float) -> None:
    with conexao() as con:
        con.execute(
            """INSERT INTO conversas (salao_id, telefone, historico, atualizado_em, humano_ate)
               VALUES (?, ?, '[]', 0, ?)
               ON CONFLICT(salao_id, telefone) DO UPDATE SET humano_ate = excluded.humano_ate""",
            (_sid(), telefone, ate),
        )


def marcar_followup(telefone: str, quando: float) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute("INSERT OR IGNORE INTO conversas (salao_id, telefone, atualizado_em) VALUES (?, ?, 0)",
                    (sid, telefone))
        con.execute("UPDATE conversas SET followup_em = ? WHERE salao_id = ? AND telefone = ?",
                    (quando, sid, telefone))


def conversas_esquecidas(agora: float, min_silencio: float = 2 * 3600,
                         max_idade: float = 18 * 3600) -> list[dict[str, Any]]:
    """Conversas com histórico recente, paradas há um tempo, ainda sem follow-up nesta pausa."""
    limiar_min = agora - max_idade
    limiar_max = agora - min_silencio
    with conexao() as con:
        rows = con.execute(
            """SELECT telefone, historico, atualizado_em, humano_ate, followup_em, wa_numero
               FROM conversas
               WHERE salao_id = ?
                 AND atualizado_em >= ? AND atualizado_em <= ?
                 AND humano_ate < ?
                 AND historico != '[]'
                 AND followup_em < atualizado_em""",
            (_sid(), limiar_min, limiar_max, agora),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- fila de envio (outbox WhatsApp) ----------
def enfileirar_envio(
    telefone: str,
    texto: str,
    *,
    instance: str = "",
    wa_numero: str = "",
    erro: str = "",
    salao_id: int | None = None,
    delay_seg: float = 8.0,
) -> int:
    """Guarda mensagem para reenvio. Idempotente o bastante: não duplica o mesmo texto pendente."""
    import time as _time
    sid = int(salao_id if salao_id is not None else _sid())
    tel = "".join(c for c in str(telefone) if c.isdigit())
    txt = (texto or "").strip()
    wa = normalizar_telefone(wa_numero)
    if not tel or not txt:
        return 0
    agora = _time.time()
    with conexao() as con:
        igual = con.execute(
            """SELECT id FROM fila_envio
               WHERE salao_id = ? AND telefone = ? AND texto = ? AND enviado_em IS NULL
               ORDER BY id DESC LIMIT 1""",
            (sid, tel, txt),
        ).fetchone()
        if igual:
            con.execute(
                """UPDATE fila_envio SET ultimo_erro = ?, proximo_em = ?,
                   wa_numero = CASE WHEN ? != '' THEN ? ELSE wa_numero END
                   WHERE id = ?""",
                ((erro or "")[:300], agora + max(2.0, delay_seg), wa, wa, igual["id"]),
            )
            return int(igual["id"])
        cur = con.execute(
            """INSERT INTO fila_envio
               (salao_id, telefone, texto, instance, wa_numero, tentativas, proximo_em, ultimo_erro, criado_em)
               VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)""",
            (sid, tel, txt, (instance or "")[:80], wa, agora + max(2.0, delay_seg),
             (erro or "")[:300], agora),
        )
        return int(cur.lastrowid)


def pendentes_envio(agora: float | None = None, limite: int = 30,
                    salao_id: int | None = None) -> list[dict[str, Any]]:
    import time as _time
    sid = int(salao_id if salao_id is not None else _sid())
    agora = float(agora if agora is not None else _time.time())
    with conexao() as con:
        rows = con.execute(
            """SELECT id, salao_id, telefone, texto, instance, wa_numero,
                      tentativas, proximo_em, ultimo_erro, criado_em
               FROM fila_envio
               WHERE salao_id = ? AND enviado_em IS NULL AND proximo_em <= ? AND tentativas < 12
               ORDER BY id ASC LIMIT ?""",
            (sid, agora, int(limite)),
        ).fetchall()
    return [dict(r) for r in rows]


def marcar_envio_ok(envio_id: int) -> None:
    import time as _time
    with conexao() as con:
        con.execute(
            "UPDATE fila_envio SET enviado_em = ?, ultimo_erro = '' WHERE id = ?",
            (_time.time(), int(envio_id)),
        )


def descartar_envio(envio_id: int, motivo: str = "descartado") -> None:
    import time as _time
    with conexao() as con:
        con.execute(
            "UPDATE fila_envio SET enviado_em = ?, ultimo_erro = ? WHERE id = ?",
            (_time.time(), (motivo or "descartado")[:300], int(envio_id)),
        )


def marcar_envio_falha(envio_id: int, erro: str, *, delay_seg: float = 15.0) -> None:
    import time as _time
    agora = _time.time()
    with conexao() as con:
        row = con.execute("SELECT tentativas FROM fila_envio WHERE id = ?", (int(envio_id),)).fetchone()
        n = int(row["tentativas"] if row else 0) + 1
        # backoff: 8, 16, 32… até ~3 min
        espera = min(180.0, max(8.0, delay_seg) * (1.6 ** min(n, 6)))
        con.execute(
            """UPDATE fila_envio SET tentativas = ?, proximo_em = ?, ultimo_erro = ?
               WHERE id = ?""",
            (n, agora + espera, (erro or "")[:300], int(envio_id)),
        )


def adiar_envio(envio_id: int, erro: str, *, delay_seg: float = 8.0) -> None:
    """Adia reenvio sem incrementar tentativas (flap de conexão)."""
    import time as _time
    agora = _time.time()
    with conexao() as con:
        con.execute(
            """UPDATE fila_envio SET proximo_em = ?, ultimo_erro = ?
               WHERE id = ?""",
            (agora + max(2.0, float(delay_seg)), (erro or "")[:300], int(envio_id)),
        )


def descartar_fila_envio_pendente(salao_id: int | None = None) -> int:
    """Marca pendentes como enviados (descarta) — evita rajada ao reconectar."""
    import time as _time
    sid = int(salao_id if salao_id is not None else _sid())
    agora = _time.time()
    with conexao() as con:
        cur = con.execute(
            """UPDATE fila_envio SET enviado_em = ?, ultimo_erro = 'descartado_disparos_seguros'
               WHERE salao_id = ? AND enviado_em IS NULL""",
            (agora, sid),
        )
        return int(cur.rowcount or 0)


def descartar_fila_envio_outro_wa(wa_atual: str, salao_id: int | None = None) -> int:
    """Descarta pendências gravadas para outro aparelho (QR trocado)."""
    import time as _time
    sid = int(salao_id if salao_id is not None else _sid())
    wa = normalizar_telefone(wa_atual)
    if not wa:
        return 0
    agora = _time.time()
    with conexao() as con:
        cur = con.execute(
            """UPDATE fila_envio SET enviado_em = ?, ultimo_erro = 'descartado_wa_trocado'
               WHERE salao_id = ? AND enviado_em IS NULL
                 AND wa_numero != '' AND wa_numero != ?""",
            (agora, sid, wa),
        )
        return int(cur.rowcount or 0)


def contar_fila_envio(salao_id: int | None = None) -> int:
    sid = int(salao_id if salao_id is not None else _sid())
    with conexao() as con:
        row = con.execute(
            "SELECT COUNT(*) AS n FROM fila_envio WHERE salao_id = ? AND enviado_em IS NULL",
            (sid,),
        ).fetchone()
    return int(row["n"] if row else 0)


def apagar_dados_cliente(telefone: str) -> None:
    """LGPD: apaga cadastro, conversa e lista de espera (agendamentos viram anônimos)."""
    sid = _sid()
    with conexao() as con:
        con.execute("DELETE FROM clientes WHERE salao_id = ? AND telefone = ?", (sid, telefone))
        con.execute("DELETE FROM conversas WHERE salao_id = ? AND telefone = ?", (sid, telefone))
        con.execute("DELETE FROM lista_espera WHERE salao_id = ? AND telefone = ?", (sid, telefone))
        con.execute("""UPDATE agendamentos SET nome_cliente = 'anônimo', telefone = 'removido',
                       comentario = NULL WHERE salao_id = ? AND telefone = ?""", (sid, telefone))


# ---------- configuracoes do salão ----------
def obter_config(chave: str, padrao: str | None = None) -> str | None:
    with conexao() as con:
        row = con.execute("SELECT valor FROM configuracoes WHERE salao_id = ? AND chave = ?",
                          (_sid(), chave)).fetchone()
        return row["valor"] if row else padrao


def salvar_config(chave: str, valor: str) -> None:
    with conexao() as con:
        con.execute(
            """INSERT INTO configuracoes (salao_id, chave, valor) VALUES (?, ?, ?)
               ON CONFLICT(salao_id, chave) DO UPDATE SET valor = excluded.valor""",
            (_sid(), chave, valor),
        )


def apagar_config(chave: str) -> None:
    with conexao() as con:
        con.execute("DELETE FROM configuracoes WHERE salao_id = ? AND chave = ?", (_sid(), chave))


# Nome do perfil do WhatsApp (pushName), só em memória: serve para identificar quem deixou recado
# sem criar cadastro de cliente (contato pessoal não pode entrar em campanha/lista de clientes).
_NOMES_WHATS: dict[tuple[int, str], str] = {}


def lembrar_nome_whats(telefone: str, nome) -> None:
    import re as _re
    n = _re.sub(r"[\[\]{}<>\r\n\t`\"]+", " ", str(nome or "")).strip()[:40]
    if not telefone or not n:
        return
    if len(_NOMES_WHATS) > 5000:
        _NOMES_WHATS.clear()
    _NOMES_WHATS[(_sid(), telefone)] = n


def nome_whats(telefone: str) -> str:
    return _NOMES_WHATS.get((_sid(), telefone), "")


def nome_salao() -> str:
    """Nome do salão: painel (banco) tem prioridade sobre config.py."""
    import config
    salvo = obter_config("nome_salao")
    if salvo and salvo.strip():
        return salvo.strip()[:80]
    return (config.NOME_BARBEARIA or "Meu Salão").strip()


# Extensões aceitas no upload da logo do salão (magic bytes + config).
_LOGO_EXTS = frozenset({"png", "jpg", "jpeg", "webp", "gif"})
_LOGO_MAX_BYTES = 2 * 1024 * 1024  # 2 MiB


def _dados_dir():
    """Pasta ao lado do SQLite (volume /app/dados no Docker)."""
    from pathlib import Path

    if CAMINHO_BANCO in (":memory:", ""):
        return Path(os.getenv("DADOS_DIR") or "dados").resolve()
    return Path(CAMINHO_BANCO).resolve().parent


def logo_dir():
    from pathlib import Path

    pasta = Path(_dados_dir()) / "logos"
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def _normalizar_ext_logo(ext: str | None) -> str | None:
    limpa = (ext or "").strip().lower()
    if limpa == "jpeg":
        limpa = "jpg"
    if limpa not in _LOGO_EXTS:
        return None
    return limpa


def _logo_ext_salva() -> str | None:
    return _normalizar_ext_logo(obter_config("logo_salao"))


def caminho_logo(salao_id: int | None = None) -> str | None:
    """Caminho absoluto da logo do salão, ou None se não houver arquivo."""
    from pathlib import Path

    sid = int(salao_id) if salao_id is not None else int(_sid())
    if salao_id is not None and int(salao_id) != int(_sid()):
        with conexao() as con:
            row = con.execute(
                "SELECT valor FROM configuracoes WHERE salao_id = ? AND chave = ?",
                (sid, "logo_salao"),
            ).fetchone()
        ext = _normalizar_ext_logo(row["valor"] if row else None)
    else:
        ext = _logo_ext_salva()
    if not ext:
        return None
    path = Path(logo_dir()) / f"{sid}.{ext}"
    return str(path) if path.is_file() else None


def url_logo_salao() -> str | None:
    """URL relativa com cache-bust se o salão tem logo."""
    path = caminho_logo()
    if not path:
        return None
    try:
        mtime = int(os.path.getmtime(path))
    except OSError:
        mtime = 0
    return f"/logo-salao?v={mtime}"


def detectar_ext_logo(conteudo: bytes, content_type: str | None = None) -> str:
    """Valida magic bytes (e content-type como dica). Levanta ValueError se inválido."""
    if not conteudo:
        raise ValueError("Arquivo de logo vazio.")
    if len(conteudo) > _LOGO_MAX_BYTES:
        raise ValueError("Logo grande demais (máx. 2 MB).")
    head = conteudo[:16]
    ext: str | None = None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    elif head.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif len(conteudo) >= 12 and head[:4] == b"RIFF" and conteudo[8:12] == b"WEBP":
        ext = "webp"
    elif head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        ext = "gif"
    if not ext:
        raise ValueError("Use PNG, JPG, WEBP ou GIF.")
    ctype = (content_type or "").split(";")[0].strip().lower()
    esperados = {
        "png": {"image/png"},
        "jpg": {"image/jpeg", "image/jpg"},
        "webp": {"image/webp"},
        "gif": {"image/gif"},
    }
    # Content-type omitido/octet-stream: ok se o magic bateu. Conflito image/* ≠ magic: rejeita.
    if ctype.startswith("image/") and ctype not in esperados[ext] and ctype != "image/*":
        raise ValueError("Tipo do arquivo não bate com a imagem.")
    return ext


def salvar_logo(conteudo: bytes, content_type: str | None = None) -> str:
    """Grava a logo do salão atual e devolve a extensão salva."""
    from pathlib import Path

    ext = detectar_ext_logo(conteudo, content_type)
    sid = int(_sid())
    pasta = Path(logo_dir())
    # Remove extensões antigas do mesmo salão.
    for velho in pasta.glob(f"{sid}.*"):
        if velho.suffix.lower().lstrip(".") in _LOGO_EXTS or velho.suffix.lower() == ".jpeg":
            with contextlib.suppress(OSError):
                velho.unlink()
    destino = pasta / f"{sid}.{ext}"
    tmp = pasta / f"{sid}.{ext}.tmp"
    tmp.write_bytes(conteudo)
    tmp.replace(destino)
    salvar_config("logo_salao", ext)
    return ext


def remover_logo() -> None:
    """Apaga a logo do salão atual (arquivo + config)."""
    from pathlib import Path

    sid = int(_sid())
    pasta = Path(logo_dir())
    for velho in pasta.glob(f"{sid}.*"):
        with contextlib.suppress(OSError):
            velho.unlink()
    with conexao() as con:
        con.execute(
            "DELETE FROM configuracoes WHERE salao_id = ? AND chave = ?",
            (_sid(), "logo_salao"),
        )


def normalizar_telefone(telefone: str) -> str:
    return "".join(c for c in (telefone or "") if c.isdigit())


def telefone_ficticio_novo() -> str:
    """Cliente de balcão sem WhatsApp: '90' + 9 dígitos (DDD 90 não existe no Brasil)."""
    import time as _t
    return f"90{int(_t.time() * 1000) % 10**9:09d}"


def telefone_ficticio(telefone: str) -> bool:
    """True para o número interno de cliente sem WhatsApp — nunca mandar mensagem."""
    t = normalizar_telefone(telefone)
    return len(t) == 11 and t.startswith("90")


def _ddd_contexto(ddd_dica: str | None = None) -> str | None:
    """DDD de 2 dígitos: dica → WhatsApp conectado → dono cadastrado → DDD_PADRAO."""
    import os

    candidatas: list[str] = []
    if ddd_dica:
        candidatas.append(ddd_dica)
    try:
        from barbearia import evolution as evo
        conn = normalizar_telefone(evo.numero_conectado() or "")
        if conn:
            candidatas.append(conn)
    except Exception:  # noqa: BLE001
        pass
    salvo = normalizar_telefone(obter_config("telefone_dono") or "")
    if salvo:
        candidatas.append(salvo)
    env_ddd = (os.getenv("DDD_PADRAO") or "").strip()
    if env_ddd:
        candidatas.append(env_ddd)
    env_dono = normalizar_telefone(os.getenv("TELEFONE_DONO") or "")
    if env_dono:
        candidatas.append(env_dono)

    for bruto in candidatas:
        d = normalizar_telefone(bruto)
        if len(d) == 2:
            return d
        if d.startswith("55") and len(d) >= 4:
            return d[2:4]
        if len(d) >= 10 and not d.startswith("55"):
            return d[:2]
    return None


def normalizar_telefone_br(telefone: str, *, ddd_dica: str | None = None) -> str:
    """Normaliza celular BR para 55 + DDD + 9 + 8 dígitos.

    Aceita faltando 55, DDD ou o 9 do celular. Se faltar DDD, usa o do
    WhatsApp conectado / dono já salvo / DDD_PADRAO.
    """
    tel = normalizar_telefone(telefone)
    if not tel:
        return ""

    ddd = _ddd_contexto(ddd_dica)

    # Já no formato internacional completo (13): 55 + DDD + 9 + 8
    if len(tel) == 13 and tel.startswith("55") and tel[4] == "9":
        return tel
    # 55 + DDD + 8 (esqueceu o 9) → insere o 9
    if len(tel) == 12 and tel.startswith("55"):
        return tel[:4] + "9" + tel[4:]
    # DDD + 9 + 8 (11) sem 55
    if len(tel) == 11 and not tel.startswith("55") and tel[2] == "9":
        return "55" + tel
    # DDD + 8 (10) sem 55 e sem 9
    if len(tel) == 10 and not tel.startswith("55"):
        return "55" + tel[:2] + "9" + tel[2:]
    # 55 + algo atípico com 11 (raro) — se parece DDD+número curto
    if len(tel) == 11 and tel.startswith("55"):
        # 55 + 9 dígitos: tratar como faltou DDD? Inseguro. Mantém e deixa validar.
        return tel
    # Só local com 9 (9 + 8) — precisa DDD
    if len(tel) == 9 and tel.startswith("9"):
        if not ddd:
            raise ValueError(
                "Faltou o DDD. Informe com DDD (ex.: 75981829675) "
                "ou conecte o WhatsApp / use o número do aparelho."
            )
        return "55" + ddd + tel
    # Só 8 dígitos locais — precisa DDD + 9
    if len(tel) == 8:
        if not ddd:
            raise ValueError(
                "Faltou o DDD. Informe com DDD (ex.: 75981829675) "
                "ou conecte o WhatsApp / use o número do aparelho."
            )
        return "55" + ddd + "9" + tel
    # Já 13+ — corta lixo; 14 com 0 à frente etc.
    if len(tel) > 13 and tel.startswith("55"):
        return tel[:13]
    return tel


def telefone_dono_cadastrado() -> str:
    """WhatsApp do dono: painel (cadastrado) tem prioridade; senão TELEFONE_DONO do .env."""
    import os
    salvo = obter_config("telefone_dono")
    if salvo and normalizar_telefone(salvo):
        try:
            return normalizar_telefone_br(salvo)
        except ValueError:
            return normalizar_telefone(salvo)
    # .env é do salão 1. Outro salão sem número cadastrado NÃO pode cair no seu
    # número: alertas iriam pra você e você viraria 'dono' da agenda dele.
    env = (os.getenv("TELEFONE_DONO") or "") if _salao_exemplo() else ""
    if normalizar_telefone(env):
        try:
            return normalizar_telefone_br(env)
        except ValueError:
            return normalizar_telefone(env)
    return (env or "").strip()


def salvar_telefone_dono(telefone: str, *, ddd_dica: str | None = None) -> str:
    """Grava o WhatsApp do dono já normalizado (55+DDD+9…)."""
    try:
        tel = normalizar_telefone_br(telefone, ddd_dica=ddd_dica)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc
    if not tel or len(tel) < 12:
        raise ValueError(
            "Informe o WhatsApp do dono (pode ser só DDD+número; "
            "completamos o 55 e o 9 se faltar). Ex.: 75981829675"
        )
    # Celular BR esperado: 13 dígitos
    if len(tel) != 13 or not tel.startswith("55"):
        raise ValueError(
            "Número incompleto. Use DDD + celular (ex.: 75981829675) "
            "ou o botão do WhatsApp conectado."
        )
    salvar_config("telefone_dono", tel)
    return tel


def listar_sem_bot() -> list[dict[str, str]]:
    """Números em que o bot NÃO conversa (amigos, família, particular)."""
    raw = obter_config("sem_bot", "[]") or "[]"
    try:
        dados = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    saida = []
    if isinstance(dados, list):
        for item in dados:
            if isinstance(item, str):
                tel = normalizar_telefone(item)
                if tel:
                    saida.append({"telefone": tel, "nome": ""})
            elif isinstance(item, dict):
                tel = normalizar_telefone(str(item.get("telefone") or ""))
                if tel:
                    saida.append({"telefone": tel, "nome": str(item.get("nome") or "")[:60]})
    return saida


def _salvar_sem_bot(itens: list[dict[str, str]]) -> None:
    salvar_config("sem_bot", json.dumps(itens, ensure_ascii=False))


def adicionar_sem_bot(telefone: str, nome: str = "") -> None:
    try:
        tel = normalizar_telefone_br(telefone)
    except ValueError:
        tel = normalizar_telefone(telefone)
    if len(tel) < 8:
        raise ValueError("Informe um telefone válido com DDD (ex.: 75999990000).")
    itens = listar_sem_bot()
    for i in itens:
        if _telefones_equivalentes(i["telefone"], tel):
            i["telefone"] = tel if len(tel) >= len(i["telefone"]) else i["telefone"]
            i["nome"] = (nome or i["nome"])[:60]
            _salvar_sem_bot(itens)
            return
    itens.append({"telefone": tel, "nome": (nome or "").strip()[:60]})
    _salvar_sem_bot(itens)


def remover_sem_bot(telefone: str) -> bool:
    tel = normalizar_telefone(telefone)
    itens = listar_sem_bot()
    novos = [i for i in itens if not _telefones_equivalentes(i["telefone"], tel)]
    if len(novos) == len(itens):
        return False
    _salvar_sem_bot(novos)
    return True


def _telefones_equivalentes(a: str, b: str) -> bool:
    """Compara números BR com/sem 55 e com DDD (evita falha por digitação parcial)."""
    a, b = normalizar_telefone(a), normalizar_telefone(b)
    if not a or not b:
        return False
    if a == b or a.endswith(b) or b.endswith(a):
        return True
    # últimos 8–9 dígitos — ignora 55/DDD/9 extra errado na digitação
    if len(a) >= 8 and len(b) >= 8 and a[-8:] == b[-8:]:
        return True
    return bool(len(a) >= 9 and len(b) >= 9 and a[-9:] == b[-9:])


def eh_sem_bot(telefone: str) -> bool:
    """True = bot deve ficar quieto (conversa particular)."""
    n = normalizar_telefone(telefone)
    if not n:
        return False
    return any(_telefones_equivalentes(n, i["telefone"]) for i in listar_sem_bot())


def _servicos_padrao() -> dict[str, tuple[float, int]]:
    import config
    if not _salao_exemplo():
        return {}
    return {str(n): (float(p), int(m)) for n, (p, m) in config.SERVICOS.items()}


def listar_servicos() -> dict[str, tuple[float, int]]:
    """Tabela de serviços: painel (banco) tem prioridade; senão config.py.

    Retorno: {nome: (preco, minutos)}.
    """
    bruto = obter_config("servicos")
    if not bruto:
        return _servicos_padrao()
    try:
        dados = json.loads(bruto)
    except json.JSONDecodeError:
        return _servicos_padrao()
    out: dict[str, tuple[float, int]] = {}
    if isinstance(dados, dict):
        itens = dados.items()
    elif isinstance(dados, list):
        itens = ((i.get("nome"), i) for i in dados if isinstance(i, dict))
    else:
        return _servicos_padrao()
    for nome, val in itens:
        if not nome:
            continue
        nome = str(nome).strip()[:80]
        if not nome:
            continue
        try:
            if isinstance(val, dict):
                preco, mins = float(val["preco"]), int(val["minutos"])
            elif isinstance(val, (list, tuple)) and len(val) >= 2:
                preco, mins = float(val[0]), int(val[1])
            else:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if mins < 5:
            mins = 5
        out[nome] = (round(preco, 2), mins)
    return out or _servicos_padrao()


def salvar_servicos(servicos: dict[str, tuple[float, int]] | list[dict]) -> None:
    """Persiste a tabela. Aceita dict nome→(preço, min) ou lista de {nome, preco, minutos}."""
    normalizado: dict[str, list] = {}
    if isinstance(servicos, dict):
        pares = servicos.items()
    else:
        pares = ((s.get("nome"), (s.get("preco"), s.get("minutos"))) for s in servicos)
    for nome, val in pares:
        nome = (str(nome) if nome is not None else "").strip()[:80]
        if not nome:
            continue
        try:
            if isinstance(val, dict):
                preco, mins = float(val["preco"]), int(val["minutos"])
            else:
                preco, mins = float(val[0]), int(val[1])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if mins < 5:
            mins = 5
        normalizado[nome] = [round(preco, 2), mins]
    if not normalizado:
        raise ValueError("Informe ao menos um serviço válido.")
    salvar_config("servicos", json.dumps(normalizado, ensure_ascii=False))


def adicionar_servico(nome: str, preco: float, minutos: int) -> None:
    nome = (nome or "").strip()[:80]
    if not nome:
        raise ValueError("Informe o nome do item/serviço.")
    if preco < 0:
        raise ValueError("Preço não pode ser negativo.")
    if minutos < 5:
        raise ValueError("Duração mínima: 5 minutos.")
    tabela = listar_servicos()
    if any(k.lower() == nome.lower() for k in tabela):
        raise ValueError(f"Já existe o item {nome}.")
    tabela[nome] = (round(float(preco), 2), int(minutos))
    salvar_servicos(tabela)


def remover_servico(nome: str) -> bool:
    """Remove um item. True se existia. Não deixa a tabela vazia."""
    nome = (nome or "").strip()
    tabela = listar_servicos()
    if nome not in tabela:
        chave = next((k for k in tabela if k.lower() == nome.lower()), None)
        if not chave:
            return False
        nome = chave
    del tabela[nome]
    if not tabela:
        raise ValueError("Não dá para remover o último item.")
    salvar_servicos(tabela)
    return True


def tabela_servicos_texto() -> str:
    """Lista amigável para a IA / WhatsApp."""
    linhas = []
    for nome, (preco, mins) in listar_servicos().items():
        linhas.append(f"- {nome}: R$ {preco:.2f} (~{mins} min)".replace(".", ","))
    return "\n".join(linhas)


def endereco() -> str:
    """Endereço do salão: painel tem prioridade sobre config.py."""
    import config
    salvo = obter_config("endereco")
    if salvo and salvo.strip():
        return salvo.strip()[:200]
    return (config.ENDERECO or "").strip() if _salao_exemplo() else ""


def endereco_partes() -> dict[str, str]:
    """Partes do endereço (CEP etc.) para o formulário do Perfil."""
    bruto = obter_config("endereco_partes")
    base = {
        "cep": "",
        "numero": "",
        "complemento": "",
        "logradouro": "",
        "bairro": "",
        "cidade": "",
        "uf": "",
    }
    if not bruto:
        return base
    try:
        dados = json.loads(bruto)
    except json.JSONDecodeError:
        return base
    if not isinstance(dados, dict):
        return base
    out = dict(base)
    for k in base:
        out[k] = str(dados.get(k) or "").strip()[:120]
    return out


def salvar_endereco(texto: str, partes: dict | None = None) -> None:
    texto = (texto or "").strip()[:200]
    if not texto:
        raise ValueError("Informe o endereço.")
    salvar_config("endereco", texto)
    if partes is not None:
        limpo = {
            "cep": str(partes.get("cep") or "").strip()[:12],
            "numero": str(partes.get("numero") or "").strip()[:20],
            "complemento": str(partes.get("complemento") or "").strip()[:60],
            "logradouro": str(partes.get("logradouro") or "").strip()[:120],
            "bairro": str(partes.get("bairro") or "").strip()[:80],
            "cidade": str(partes.get("cidade") or "").strip()[:80],
            "uf": str(partes.get("uf") or "").strip()[:2].upper(),
        }
        salvar_config("endereco_partes", json.dumps(limpo, ensure_ascii=False))


def _barbeiros_padrao() -> dict[str, dict[str, Any]]:
    import config
    out: dict[str, dict[str, Any]] = {}
    if not _salao_exemplo():
        return out
    for nome, info in config.BARBEIROS.items():
        out[str(nome)] = {
            "folgas": list(info.get("folgas") or []),
            "especialidade": str(info.get("especialidade") or ""),
        }
    return out


def listar_barbeiros() -> dict[str, dict[str, Any]]:
    """Equipe: {nome: {folgas: [0-6], especialidade: str}}."""
    bruto = obter_config("barbeiros")
    if not bruto:
        return _barbeiros_padrao()
    try:
        dados = json.loads(bruto)
    except json.JSONDecodeError:
        return _barbeiros_padrao()
    out: dict[str, dict[str, Any]] = {}
    if isinstance(dados, dict):
        itens = dados.items()
    elif isinstance(dados, list):
        itens = ((i.get("nome"), i) for i in dados if isinstance(i, dict))
    else:
        return _barbeiros_padrao()
    for nome, val in itens:
        if not nome:
            continue
        nome = str(nome).strip()[:60]
        if not nome:
            continue
        if not isinstance(val, dict):
            val = {}
        folgas_raw = val.get("folgas") or []
        folgas: list[int] = []
        for f in folgas_raw:
            try:
                fi = int(f)
            except (TypeError, ValueError):
                continue
            if 0 <= fi <= 6:
                folgas.append(fi)
        item = {
            "folgas": sorted(set(folgas)),
            "especialidade": str(val.get("especialidade") or "")[:80],
        }
        alm = _normalizar_almoco_bloco(val.get("almoco"))
        if alm:
            item["almoco"] = alm
        por_dia = _normalizar_almoco_por_dia(val.get("almoco_por_dia"))
        if por_dia:
            item["almoco_por_dia"] = por_dia
        out[nome] = item
    return out or _barbeiros_padrao()


def _hhmm_ok(txt: str | None) -> str | None:
    t = (txt or "").strip()
    if not re.fullmatch(r"[0-2]?\d:[0-5]\d", t or ""):
        return None
    h, m = map(int, t.split(":"))
    if h > 23:
        return None
    return f"{h:02d}:{m:02d}"


def _normalizar_almoco_bloco(val: Any) -> dict[str, str] | None:
    if not isinstance(val, dict):
        return None
    ini = _hhmm_ok(val.get("inicio") or val.get("inicio_hm"))
    fim = _hhmm_ok(val.get("fim") or val.get("fim_hm"))
    if not ini or not fim or ini >= fim:
        return None
    return {"inicio": ini, "fim": fim}


def _normalizar_almoco_por_dia(val: Any) -> dict[str, dict[str, str] | None]:
    """Mapa weekday(0-6) → {inicio,fim} ou None (sem almoço naquele dia)."""
    if not isinstance(val, dict):
        return {}
    out: dict[str, dict[str, str] | None] = {}
    for k, v in val.items():
        try:
            dia = str(int(k))
            if not (0 <= int(dia) <= 6):
                continue
        except (TypeError, ValueError):
            continue
        if v in (None, "", False):
            out[dia] = None
            continue
        bloco = _normalizar_almoco_bloco(v)
        if bloco:
            out[dia] = bloco
    return out


def almoco_salao() -> dict[str, Any]:
    """Almoço do salão: modo fixo ou por dia da semana.

    Formato: {
      "modo": "fixo" | "por_dia",
      "fixo": {"inicio","fim"} | null,
      "por_dia": {"0": {...}|null, ...}
    }

    Sem cadastro no painel → sem pausa (agenda contínua do abre ao fecha).
    Não herda mais config.ALMOCO automaticamente.
    """
    bruto = obter_config("almoco_json")
    if not bruto:
        return {"modo": "fixo", "fixo": None, "por_dia": {}}
    try:
        dados = json.loads(bruto)
    except json.JSONDecodeError:
        return {"modo": "fixo", "fixo": None, "por_dia": {}}
    if not isinstance(dados, dict):
        return {"modo": "fixo", "fixo": None, "por_dia": {}}
    modo = "por_dia" if dados.get("modo") == "por_dia" else "fixo"
    return {
        "modo": modo,
        "fixo": _normalizar_almoco_bloco(dados.get("fixo")),
        "por_dia": _normalizar_almoco_por_dia(dados.get("por_dia")),
    }


def salvar_almoco_salao(*, modo: str, fixo: dict | None = None,
                        por_dia: dict | None = None) -> None:
    modo = "por_dia" if modo == "por_dia" else "fixo"
    payload = {
        "modo": modo,
        "fixo": _normalizar_almoco_bloco(fixo) if fixo is not None else None,
        "por_dia": _normalizar_almoco_por_dia(por_dia or {}),
    }
    if modo == "fixo" and not payload["fixo"]:
        # limpar = herda config.py
        payload["fixo"] = None
    salvar_config("almoco_json", json.dumps(payload, ensure_ascii=False))


def salvar_barbeiros(barbeiros: dict[str, dict] | list[dict]) -> None:
    """Persiste a equipe. Aceita dict ou lista de {nome, especialidade, folgas, almoco...}."""
    # preserva almoço já salvo se a lista nova não trouxer o campo
    atual = listar_barbeiros()
    normalizado: dict[str, dict] = {}
    pares = barbeiros.items() if isinstance(barbeiros, dict) else ((b.get("nome"), b) for b in barbeiros)
    for nome, val in pares:
        nome = (str(nome) if nome is not None else "").strip()[:60]
        if not nome:
            continue
        if not isinstance(val, dict):
            val = {}
        folgas = []
        for f in val.get("folgas") or []:
            try:
                fi = int(f)
            except (TypeError, ValueError):
                continue
            if 0 <= fi <= 6:
                folgas.append(fi)
        # renomeado: o almoço personalizado vem junto
        antigo = atual.get(nome) or atual.get(str(val.get("nome_antigo") or "").strip()) or {}
        item = {
            "folgas": sorted(set(folgas)),
            "especialidade": str(val.get("especialidade") or "")[:80],
        }
        if "almoco" in val:
            alm = _normalizar_almoco_bloco(val.get("almoco"))
            if alm:
                item["almoco"] = alm
        elif antigo.get("almoco"):
            item["almoco"] = antigo["almoco"]
        if "almoco_por_dia" in val:
            por = _normalizar_almoco_por_dia(val.get("almoco_por_dia"))
            if por:
                item["almoco_por_dia"] = por
        elif antigo.get("almoco_por_dia"):
            item["almoco_por_dia"] = antigo["almoco_por_dia"]
        normalizado[nome] = item
    if not normalizado:
        raise ValueError("Informe ao menos um profissional.")
    salvar_config("barbeiros", json.dumps(normalizado, ensure_ascii=False))


def salvar_almoco_barbeiro(nome: str, *, almoco: dict | None = None,
                           almoco_por_dia: dict | None = None,
                           limpar: bool = False) -> None:
    """Almoço personalizado do profissional (ou limpa para herdar o do salão)."""
    nome = (nome or "").strip()
    equipe = listar_barbeiros()
    chave = next((k for k in equipe if k.lower() == nome.lower()), None)
    if not chave:
        raise ValueError("Profissional não encontrado.")
    info = dict(equipe[chave])
    if limpar:
        # chave presente + valor vazio = apagar (não herdar o antigo em salvar_barbeiros)
        info["almoco"] = None
        info["almoco_por_dia"] = {}
    else:
        if almoco is not None:
            info["almoco"] = _normalizar_almoco_bloco(almoco)
        if almoco_por_dia is not None:
            info["almoco_por_dia"] = _normalizar_almoco_por_dia(almoco_por_dia)
    equipe[chave] = info
    salvar_barbeiros(equipe)


def futuros_com(*, barbeiro: str | None = None, servico: str | None = None,
                weekdays: set[int] | None = None) -> list[dict[str, Any]]:
    """Horários futuros (confirmados/pendentes) de um barbeiro ou serviço."""
    from datetime import datetime
    agora_txt = datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        from barbearia import agenda as _ag
        agora_txt = _ag.agora().strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        pass
    sql = ("SELECT id, nome_cliente, telefone, barbeiro, servico, inicio FROM agendamentos "
           "WHERE salao_id = ? AND status IN ('confirmado','pendente') AND inicio >= ?")
    params: list[Any] = [_sid(), agora_txt]
    if barbeiro is not None:
        sql += " AND barbeiro = ?"
        params.append(barbeiro)
    if servico is not None:
        sql += " AND servico = ?"
        params.append(servico)
    with conexao() as con:
        rows = [dict(r) for r in con.execute(sql + " ORDER BY inicio", params).fetchall()]
    if weekdays is not None:
        rows = [r for r in rows
                if datetime.strptime(r["inicio"], "%Y-%m-%d %H:%M").weekday() in weekdays]
    return rows


def renomear_barbeiro(antigo: str, novo: str) -> int:
    """Leva o nome novo para tudo que guarda o nome do profissional.

    Sem isso, os horários marcados ficam no nome antigo e a agenda do nome novo
    parece vazia — dava para marcar duas pessoas no mesmo horário."""
    antigo, novo = (antigo or "").strip(), (novo or "").strip()
    if not antigo or not novo or antigo == novo:
        return 0
    sid = _sid()
    with conexao() as con:
        n = con.execute("UPDATE agendamentos SET barbeiro = ? WHERE salao_id = ? AND barbeiro = ?",
                        (novo, sid, antigo)).rowcount
        for tabela in ("bloqueios", "lista_espera", "reservas_temp"):
            con.execute(f"UPDATE {tabela} SET barbeiro = ? WHERE salao_id = ? AND barbeiro = ?",  # noqa: S608
                        (novo, sid, antigo))
        con.execute("UPDATE clientes SET barbeiro_preferido = ? WHERE salao_id = ? "
                    "AND barbeiro_preferido = ?", (novo, sid, antigo))
        con.execute("UPDATE usuarios SET barbeiro_nome = ? WHERE salao_id = ? AND barbeiro_nome = ?",
                    (novo, sid, antigo))
    return n


def renomear_servico(antigo: str, novo: str) -> int:
    """Horários e lista de espera seguem o nome novo do serviço."""
    antigo, novo = (antigo or "").strip(), (novo or "").strip()
    if not antigo or not novo or antigo == novo:
        return 0
    sid = _sid()
    with conexao() as con:
        n = con.execute("UPDATE agendamentos SET servico = ? WHERE salao_id = ? AND servico = ?",
                        (novo, sid, antigo)).rowcount
        con.execute("UPDATE lista_espera SET servico = ? WHERE salao_id = ? AND servico = ?",
                    (novo, sid, antigo))
    return n


def remover_barbeiro(nome: str) -> bool:
    """Remove um profissional. True se existia."""
    nome = (nome or "").strip()
    equipe = listar_barbeiros()
    if nome not in equipe:
        # tenta match case-insensitive
        chave = next((k for k in equipe if k.lower() == nome.lower()), None)
        if not chave:
            return False
        nome = chave
    del equipe[nome]
    if not equipe:
        raise ValueError("Não dá para remover o último profissional.")
    salvar_barbeiros(equipe)
    return True


def adicionar_barbeiro(nome: str, especialidade: str = "", folgas: list[int] | None = None) -> None:
    nome = (nome or "").strip()[:60]
    if not nome:
        raise ValueError("Informe o nome do profissional.")
    equipe = listar_barbeiros()
    if any(k.lower() == nome.lower() for k in equipe):
        raise ValueError(f"Já existe alguém chamado {nome}.")
    equipe[nome] = {
        "especialidade": (especialidade or "").strip()[:80],
        "folgas": list(folgas or []),
    }
    salvar_barbeiros(equipe)


def tabela_barbeiros_texto() -> str:
    from barbearia import agenda
    linhas = []
    for nome, info in listar_barbeiros().items():
        esp = info.get("especialidade") or "cortes em geral"
        folgas = info.get("folgas") or []
        extra = ""
        if folgas:
            dias = ", ".join(agenda.DIAS_SEMANA[f] for f in folgas if 0 <= f <= 6)
            extra = f" (folga: {dias})"
        linhas.append(f"- {nome}: manda bem em {esp}{extra}")
    return "\n".join(linhas)


# ---------- despesas ----------
def listar_despesas(limite: int = 100) -> list[dict[str, Any]]:
    sid = _sid()
    with conexao() as con:
        rows = con.execute(
            """SELECT id, data, descricao, valor, categoria, criado_em FROM despesas
               WHERE salao_id = ?
               ORDER BY data DESC, id DESC LIMIT ?""",
            (sid, limite),
        ).fetchall()
    return [dict(r) for r in rows]


def adicionar_despesa(data: str, descricao: str, valor: float, categoria: str = "") -> None:
    descricao = descricao.strip()
    if not descricao:
        raise ValueError("Informe a descrição da despesa.")
    if valor <= 0:
        raise ValueError("Valor da despesa deve ser maior que zero.")
    sid = _sid()
    with conexao() as con:
        con.execute(
            """INSERT INTO despesas (salao_id, data, descricao, valor, categoria)
               VALUES (?, ?, ?, ?, ?)""",
            (sid, data, descricao, float(valor), categoria.strip()),
        )


def apagar_despesa(despesa_id: int) -> None:
    sid = _sid()
    with conexao() as con:
        con.execute(
            "DELETE FROM despesas WHERE salao_id = ? AND id = ?",
            (sid, despesa_id),
        )


def total_despesas_mes(ano_mes: str) -> float:
    sid = _sid()
    with conexao() as con:
        row = con.execute(
            """SELECT COALESCE(SUM(valor), 0) AS total FROM despesas
               WHERE salao_id = ? AND data LIKE ?""",
            (sid, f"{ano_mes}%"),
        ).fetchone()
    return float(row["total"])


def total_despesas_periodo(inicio: str, fim: str) -> float:
    """Soma das despesas entre duas datas AAAA-MM-DD (inclusivas)."""
    with conexao() as con:
        row = con.execute(
            """SELECT COALESCE(SUM(valor), 0) AS total FROM despesas
               WHERE salao_id = ? AND data >= ? AND data <= ?""",
            (_sid(), inicio, fim),
        ).fetchone()
    return float(row["total"])


# ---------- estoque (itens físicos da barbearia) ----------
def listar_estoque() -> list[dict[str, Any]]:
    sid = _sid()
    with conexao() as con:
        rows = con.execute(
            """SELECT id, nome, quantidade, unidade, minimo, observacao, atualizado_em
               FROM estoque WHERE salao_id = ?
               ORDER BY lower(nome), id""",
            (sid,),
        ).fetchall()
    return [dict(r) for r in rows]


def adicionar_estoque(
    nome: str,
    quantidade: float = 0,
    unidade: str = "un",
    minimo: float = 0,
    observacao: str = "",
) -> int:
    nome = (nome or "").strip()
    if not nome:
        raise ValueError("Informe o nome do item.")
    unidade = (unidade or "un").strip()[:20] or "un"
    observacao = (observacao or "").strip()[:200]
    try:
        qtd = float(quantidade)
        min_q = float(minimo)
    except (TypeError, ValueError) as exc:
        raise ValueError("Quantidade inválida.") from exc
    if qtd < 0 or min_q < 0:
        raise ValueError("Quantidade e mínimo não podem ser negativos.")
    sid = _sid()
    with conexao() as con:
        igual = con.execute(
            "SELECT id FROM estoque WHERE salao_id = ? AND lower(nome) = lower(?)",
            (sid, nome),
        ).fetchone()
        if igual:
            raise ValueError(f"Já existe '{nome}' no estoque.")
        cur = con.execute(
            """INSERT INTO estoque
               (salao_id, nome, quantidade, unidade, minimo, observacao)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (sid, nome[:80], qtd, unidade, min_q, observacao),
        )
        return int(cur.lastrowid)


def atualizar_estoque(
    item_id: int,
    *,
    nome: str | None = None,
    quantidade: float | None = None,
    unidade: str | None = None,
    minimo: float | None = None,
    observacao: str | None = None,
) -> None:
    sid = _sid()
    with conexao() as con:
        row = con.execute(
            "SELECT * FROM estoque WHERE salao_id = ? AND id = ?",
            (sid, item_id),
        ).fetchone()
        if not row:
            raise ValueError("Item de estoque não encontrado.")
        novo_nome = (nome if nome is not None else row["nome"]).strip()
        if not novo_nome:
            raise ValueError("Informe o nome do item.")
        try:
            nova_qtd = float(quantidade if quantidade is not None else row["quantidade"])
            novo_min = float(minimo if minimo is not None else row["minimo"])
        except (TypeError, ValueError) as exc:
            raise ValueError("Quantidade inválida.") from exc
        if nova_qtd < 0 or novo_min < 0:
            raise ValueError("Quantidade e mínimo não podem ser negativos.")
        nova_un = (
            (unidade if unidade is not None else row["unidade"]) or "un"
        ).strip()[:20] or "un"
        nova_obs = (
            observacao if observacao is not None else row["observacao"] or ""
        ).strip()[:200]
        conflito = con.execute(
            """SELECT id FROM estoque
               WHERE salao_id = ? AND lower(nome) = lower(?) AND id != ?""",
            (sid, novo_nome, item_id),
        ).fetchone()
        if conflito:
            raise ValueError(f"Já existe '{novo_nome}' no estoque.")
        con.execute(
            """UPDATE estoque
               SET nome = ?, quantidade = ?, unidade = ?, minimo = ?,
                   observacao = ?, atualizado_em = CURRENT_TIMESTAMP
               WHERE salao_id = ? AND id = ?""",
            (novo_nome[:80], nova_qtd, nova_un, novo_min, nova_obs, sid, item_id),
        )


def apagar_estoque(item_id: int) -> bool:
    sid = _sid()
    with conexao() as con:
        cur = con.execute(
            "DELETE FROM estoque WHERE salao_id = ? AND id = ?",
            (sid, item_id),
        )
        return cur.rowcount > 0


def ajustar_estoque(item_id: int, delta: float) -> float:
    """Soma delta à quantidade (pode ser negativo). Não deixa abaixo de zero. Devolve a nova qtd."""
    sid = _sid()
    with conexao() as con:
        row = con.execute(
            "SELECT quantidade FROM estoque WHERE salao_id = ? AND id = ?", (sid, item_id),
        ).fetchone()
        if not row:
            raise ValueError("Item de estoque não encontrado.")
        nova = round(max(0.0, float(row["quantidade"] or 0) + float(delta)), 2)
        con.execute(
            "UPDATE estoque SET quantidade = ?, atualizado_em = CURRENT_TIMESTAMP "
            "WHERE salao_id = ? AND id = ?",
            (nova, sid, item_id),
        )
    return nova


def estoque_baixo() -> list[dict[str, Any]]:
    """Itens com quantidade <= mínimo (mínimo > 0)."""
    return [
        i for i in listar_estoque()
        if float(i["minimo"] or 0) > 0 and float(i["quantidade"] or 0) <= float(i["minimo"])
    ]


# ---------- autonomia: reservas temporárias / faltas / clube ----------
def limpar_reservas_expiradas() -> None:
    import time
    with conexao() as con:
        con.execute(
            "DELETE FROM reservas_temp WHERE salao_id = ? AND expira_em < ?",
            (_sid(), time.time()),
        )


def reservar_horario_temp(
    telefone: str, barbeiro: str, inicio: str, fim: str, *, ttl_seg: int = 180,
) -> int:
    """Pré-reserva (negociação) — some dos livres até expirar ou confirmar."""
    import time
    limpar_reservas_expiradas()
    sid = _sid()
    expira = time.time() + max(30, min(int(ttl_seg), 900))
    with conexao() as con:
        # uma reserva ativa por telefone
        con.execute(
            "DELETE FROM reservas_temp WHERE salao_id = ? AND telefone = ?",
            (sid, telefone),
        )
        cur = con.execute(
            """INSERT INTO reservas_temp
               (salao_id, telefone, barbeiro, inicio, fim, expira_em)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (sid, telefone, barbeiro, inicio, fim, expira),
        )
        return int(cur.lastrowid)


def liberar_reservas_telefone(telefone: str) -> None:
    with conexao() as con:
        con.execute(
            "DELETE FROM reservas_temp WHERE salao_id = ? AND telefone = ?",
            (_sid(), telefone),
        )


def reservas_ativas(barbeiro: str | None = None) -> list[dict[str, Any]]:
    limpar_reservas_expiradas()
    import time
    q = """SELECT * FROM reservas_temp
           WHERE salao_id = ? AND expira_em >= ?"""
    args: list[Any] = [_sid(), time.time()]
    if barbeiro:
        q += " AND barbeiro = ?"
        args.append(barbeiro)
    with conexao() as con:
        return [dict(r) for r in con.execute(q, args).fetchall()]


def registrar_falta_cliente(telefone: str) -> int:
    sid = _sid()
    with conexao() as con:
        con.execute("INSERT OR IGNORE INTO clientes (salao_id, telefone) VALUES (?, ?)", (sid, telefone))
        con.execute(
            "UPDATE clientes SET faltas = COALESCE(faltas, 0) + 1 WHERE salao_id = ? AND telefone = ?",
            (sid, telefone),
        )
        row = con.execute(
            "SELECT faltas FROM clientes WHERE salao_id = ? AND telefone = ?",
            (sid, telefone),
        ).fetchone()
        return int(row["faltas"] if row else 0)


def faltas_cliente(telefone: str) -> int:
    with conexao() as con:
        row = con.execute(
            "SELECT faltas FROM clientes WHERE salao_id = ? AND telefone = ?",
            (_sid(), telefone),
        ).fetchone()
        return int(row["faltas"] or 0) if row else 0


def listar_clube_planos(*, so_ativos: bool = True) -> list[dict[str, Any]]:
    q = "SELECT * FROM clube_planos WHERE salao_id = ?"
    if so_ativos:
        q += " AND ativo = 1"
    q += " ORDER BY nome"
    with conexao() as con:
        return [dict(r) for r in con.execute(q, (_sid(),)).fetchall()]


def salvar_clube_plano(
    *,
    plano_id: int | None = None,
    nome: str,
    valor_mensal: float,
    beneficios: str = "",
    dia_cobranca: int = 10,
) -> int:
    sid = _sid()
    nome = (nome or "").strip()[:80]
    if not nome:
        raise ValueError("Nome do plano obrigatório.")
    dia = max(1, min(int(dia_cobranca), 28))
    with conexao() as con:
        if plano_id:
            con.execute(
                """UPDATE clube_planos
                   SET nome = ?, valor_mensal = ?, beneficios = ?, dia_cobranca = ?
                   WHERE salao_id = ? AND id = ?""",
                (nome, float(valor_mensal), (beneficios or "")[:500], dia, sid, plano_id),
            )
            return int(plano_id)
        cur = con.execute(
            """INSERT INTO clube_planos
               (salao_id, nome, valor_mensal, beneficios, dia_cobranca)
               VALUES (?, ?, ?, ?, ?)""",
            (sid, nome, float(valor_mensal), (beneficios or "")[:500], dia),
        )
        return int(cur.lastrowid)


def listar_clube_membros(*, so_ativos: bool = True) -> list[dict[str, Any]]:
    q = """SELECT m.*, p.nome AS plano_nome
           FROM clube_membros m
           JOIN clube_planos p ON p.id = m.plano_id AND p.salao_id = m.salao_id
           WHERE m.salao_id = ?"""
    if so_ativos:
        q += " AND m.ativo = 1"
    q += " ORDER BY m.proximo_vencimento, m.nome"
    with conexao() as con:
        return [dict(r) for r in con.execute(q, (_sid(),)).fetchall()]


def membro_clube_por_telefone(telefone: str) -> dict[str, Any] | None:
    with conexao() as con:
        row = con.execute(
            """SELECT m.*, p.nome AS plano_nome
               FROM clube_membros m
               JOIN clube_planos p ON p.id = m.plano_id AND p.salao_id = m.salao_id
               WHERE m.salao_id = ? AND m.telefone = ? AND m.ativo = 1
               LIMIT 1""",
            (_sid(), telefone),
        ).fetchone()
        return dict(row) if row else None


# ---------- conversas sinalizadas (o que o filtro do bot barrou/corrigiu) ----------
def registrar_sinalizacao(telefone: str, motivo: str, trecho: str = "") -> None:
    """Guarda para o dono revisar. Nunca derruba o atendimento."""
    try:
        with conexao() as con:
            con.execute(
                "INSERT INTO sinalizacoes (salao_id, telefone, motivo, trecho) VALUES (?, ?, ?, ?)",
                (_sid(), telefone or "", (motivo or "")[:60], (trecho or "")[:300]),
            )
            # mantém só as 300 mais recentes por salão
            con.execute(
                """DELETE FROM sinalizacoes WHERE salao_id = ? AND id NOT IN
                   (SELECT id FROM sinalizacoes WHERE salao_id = ? ORDER BY id DESC LIMIT 300)""",
                (_sid(), _sid()),
            )
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("Falha ao registrar sinalização", exc_info=True)


def sinalizacao_recente(telefone: str, motivos: tuple[str, ...], segundos: int) -> bool:
    """Já houve sinalização com um desses motivos para esse número nos últimos N segundos?"""
    if not telefone or not motivos:
        return False
    marcas = ",".join("?" for _ in motivos)
    with conexao() as con:
        row = con.execute(
            f"SELECT 1 FROM sinalizacoes WHERE salao_id = ? AND telefone = ? AND motivo IN ({marcas}) "
            "AND criado_em >= datetime('now', ?) LIMIT 1",
            (_sid(), telefone, *motivos, f"-{int(segundos)} seconds"),
        ).fetchone()
    return bool(row)


def listar_sinalizacoes(limite: int = 60) -> list[dict]:
    with conexao() as con:
        rows = con.execute(
            "SELECT * FROM sinalizacoes WHERE salao_id = ? ORDER BY id DESC LIMIT ?",
            (_sid(), max(1, min(int(limite), 300))),
        ).fetchall()
    return [dict(r) for r in rows]


def contar_sinalizacoes_novas() -> int:
    with conexao() as con:
        r = con.execute(
            "SELECT COUNT(*) AS n FROM sinalizacoes WHERE salao_id = ? AND visto = 0", (_sid(),),
        ).fetchone()
    return int(r["n"] if r else 0)


def marcar_sinalizacoes_vistas() -> None:
    with conexao() as con:
        con.execute("UPDATE sinalizacoes SET visto = 1 WHERE salao_id = ?", (_sid(),))


# ---------- histórico de conexão do WhatsApp (quando e por que caiu) ----------
def registrar_wa_evento(salao_id: int, estado: str, motivo: str = "", detalhe: str = "") -> None:
    """Grava mudança de estado. Ignora repetição do mesmo estado em sequência. Nunca levanta."""
    import time as _t
    try:
        with conexao() as con:
            ult = con.execute(
                "SELECT estado, motivo, ts FROM wa_eventos WHERE salao_id = ? ORDER BY id DESC LIMIT 1",
                (int(salao_id),),
            ).fetchone()
            if ult and ult["estado"] == estado and (ult["motivo"] or "") == (motivo or ""):
                return
            con.execute(
                "INSERT INTO wa_eventos (salao_id, ts, estado, motivo, detalhe) VALUES (?, ?, ?, ?, ?)",
                (int(salao_id), _t.time(), (estado or "")[:30], (motivo or "")[:80], (detalhe or "")[:200]),
            )
            con.execute(
                """DELETE FROM wa_eventos WHERE salao_id = ? AND id NOT IN
                   (SELECT id FROM wa_eventos WHERE salao_id = ? ORDER BY id DESC LIMIT 200)""",
                (int(salao_id), int(salao_id)),
            )
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("Falha ao registrar evento de WhatsApp", exc_info=True)


def ultimos_wa_eventos(limite: int = 8) -> list[dict]:
    with conexao() as con:
        rows = con.execute(
            "SELECT * FROM wa_eventos WHERE salao_id = ? ORDER BY id DESC LIMIT ?",
            (_sid(), max(1, min(int(limite), 100))),
        ).fetchall()
    return [dict(r) for r in rows]


def wa_fora_desde() -> float | None:
    """Desde quando (timestamp) o WhatsApp está fora; None se o último estado é 'open' ou não há registro."""
    with conexao() as con:
        ult = con.execute(
            "SELECT estado, ts FROM wa_eventos WHERE salao_id = ? ORDER BY id DESC LIMIT 1", (_sid(),),
        ).fetchone()
        if not ult or ult["estado"] == "open":
            return None
        # início da queda = primeiro evento não-open depois do último open
        aberto = con.execute(
            "SELECT id FROM wa_eventos WHERE salao_id = ? AND estado = 'open' ORDER BY id DESC LIMIT 1",
            (_sid(),),
        ).fetchone()
        base = int(aberto["id"]) if aberto else 0
        primeiro = con.execute(
            "SELECT ts FROM wa_eventos WHERE salao_id = ? AND id > ? ORDER BY id LIMIT 1", (_sid(), base),
        ).fetchone()
    return float(primeiro["ts"]) if primeiro else float(ult["ts"])


# ---------- rascunho de agendamento (sobrevive a reinício/deploy) ----------
def salvar_rascunho(telefone: str, dados: dict, expira: float) -> None:
    import json as _j
    try:
        with conexao() as con:
            con.execute(
                "INSERT INTO rascunhos (salao_id, telefone, dados, expira) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(salao_id, telefone) DO UPDATE SET dados = excluded.dados, expira = excluded.expira",
                (_sid(), telefone, _j.dumps(dados, ensure_ascii=False, default=str), float(expira)),
            )
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("Falha ao salvar rascunho", exc_info=True)


def obter_rascunho(telefone: str) -> dict:
    import json as _j
    import time as _t
    try:
        with conexao() as con:
            r = con.execute(
                "SELECT dados, expira FROM rascunhos WHERE salao_id = ? AND telefone = ?",
                (_sid(), telefone),
            ).fetchone()
        if not r or float(r["expira"]) <= _t.time():
            return {}
        d = _j.loads(r["dados"])
        d["expira"] = float(r["expira"])
        return d
    except Exception:  # noqa: BLE001
        return {}


def apagar_rascunho(telefone: str) -> None:
    try:
        with conexao() as con:
            con.execute("DELETE FROM rascunhos WHERE salao_id = ? AND telefone = ?", (_sid(), telefone))
    except Exception:  # noqa: BLE001
        pass


# ---------- caixa de entrada: nada que o cliente mandou se perde num reinício ----------
def registrar_recebida(telefone: str, texto: str, wa_id: str = "", ts_msg: float | None = None) -> int | None:
    """Grava a mensagem ANTES de processar. Devolve o id; 0 se já existia (reentrega); None se deu erro."""
    import time as _t
    agora = _t.time()
    try:
        with conexao() as con:
            cur = con.execute(
                "INSERT OR IGNORE INTO mensagens_recebidas (salao_id, telefone, texto, wa_id, ts_msg, criado_em) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (_sid(), telefone, texto, wa_id or "", float(ts_msg or agora), agora),
            )
            return int(cur.lastrowid) if cur.rowcount else 0  # 0 = já existia (reentrega)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("Falha ao registrar mensagem recebida", exc_info=True)
        return None


def marcar_recebidas(ids: list[int], estado: str) -> None:
    ids = [int(i) for i in ids if i]
    if not ids:
        return
    with conexao() as con:
        con.execute(
            f"UPDATE mensagens_recebidas SET estado = ? WHERE salao_id = ? AND id IN ({','.join('?' * len(ids))})",
            (estado, _sid(), *ids),
        )


def ultimas_recebidas(limite: int = 15, telefone: str | None = None) -> list[dict]:
    with conexao() as con:
        if telefone:
            rows = con.execute(
                "SELECT * FROM mensagens_recebidas WHERE salao_id = ? AND telefone = ? ORDER BY id DESC LIMIT ?",
                (_sid(), telefone, int(limite)),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM mensagens_recebidas WHERE salao_id = ? ORDER BY id DESC LIMIT ?",
                (_sid(), int(limite)),
            ).fetchall()
    return [dict(r) for r in rows]


def recebidas_pendentes(max_idade_seg: float = 24 * 3600) -> list[dict]:
    """Mensagens que o cliente mandou e ficaram sem resposta (bot fora do ar, erro…), da mais antiga."""
    import time as _t
    with conexao() as con:
        rows = con.execute(
            "SELECT * FROM mensagens_recebidas WHERE salao_id = ? AND estado = 'pendente' AND ts_msg >= ? "
            "ORDER BY ts_msg",
            (_sid(), _t.time() - float(max_idade_seg)),
        ).fetchall()
    return [dict(r) for r in rows]


def expirar_recebidas_antigas(max_idade_seg: float = 24 * 3600) -> int:
    import time as _t
    with conexao() as con:
        cur = con.execute(
            "UPDATE mensagens_recebidas SET estado = 'antiga' WHERE salao_id = ? AND estado = 'pendente' "
            "AND ts_msg < ?",
            (_sid(), _t.time() - float(max_idade_seg)),
        )
        con.execute(
            "DELETE FROM mensagens_recebidas WHERE salao_id = ? AND estado != 'pendente' AND criado_em < ?",
            (_sid(), _t.time() - 14 * 24 * 3600),
        )
        return cur.rowcount or 0


# ---------- campanhas (lista de ano novo, natal, feriado…) ----------
def criar_campanha(tipo: str, titulo: str, mensagem: str, data_ini: str, data_fim: str,
                   hora_ini: str = "", hora_fim: str = "") -> dict[str, Any]:
    import secrets
    token = secrets.token_urlsafe(9)
    with conexao() as con:
        cur = con.execute(
            "INSERT INTO campanhas (salao_id, token, tipo, titulo, mensagem, data_ini, data_fim, "
            "hora_ini, hora_fim) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (_sid(), token, tipo, titulo, mensagem, data_ini, data_fim, hora_ini or "", hora_fim or ""),
        )
        cid = int(cur.lastrowid)
    return obter_campanha(cid) or {}


def obter_campanha(cid: int) -> dict[str, Any] | None:
    with conexao() as con:
        row = con.execute("SELECT * FROM campanhas WHERE salao_id = ? AND id = ?", (_sid(), int(cid))).fetchone()
    return dict(row) if row else None


def campanha_por_token(token: str) -> dict[str, Any] | None:
    """Busca pública pelo token do link (sem filtro de salão — o token é o segredo)."""
    t = (token or "").strip()
    if not t or len(t) > 64:
        return None
    with conexao() as con:
        row = con.execute("SELECT * FROM campanhas WHERE token = ?", (t,)).fetchone()
    return dict(row) if row else None


def contar_marcacoes_campanha() -> int:
    """Quantos agendamentos (confirmados ou pendentes, futuros ou não) vieram de um link de campanha."""
    with conexao() as con:
        row = con.execute(
            "SELECT COUNT(*) AS n FROM agendamentos WHERE salao_id = ? AND origem = 'campanha' "
            "AND status IN ('confirmado', 'pendente')",
            (_sid(),),
        ).fetchone()
    return int(row["n"] or 0) if row else 0


def listar_campanhas(limite: int = 20) -> list[dict[str, Any]]:
    with conexao() as con:
        rows = con.execute(
            "SELECT * FROM campanhas WHERE salao_id = ? ORDER BY id DESC LIMIT ?", (_sid(), int(limite)),
        ).fetchall()
    return [dict(r) for r in rows]


def definir_campanha_ativa(cid: int, ativa: bool) -> None:
    with conexao() as con:
        con.execute("UPDATE campanhas SET ativa = ? WHERE salao_id = ? AND id = ?",
                    (1 if ativa else 0, _sid(), int(cid)))


def apagar_campanha(cid: int) -> None:
    with conexao() as con:
        con.execute("DELETE FROM campanhas WHERE salao_id = ? AND id = ?", (_sid(), int(cid)))
        con.execute("DELETE FROM campanha_envios WHERE salao_id = ? AND campanha_id = ?", (_sid(), int(cid)))


def telefones_ja_enviados(cid: int) -> set[str]:
    with conexao() as con:
        rows = con.execute(
            "SELECT telefone FROM campanha_envios WHERE salao_id = ? AND campanha_id = ?", (_sid(), int(cid)),
        ).fetchall()
    return {r["telefone"] for r in rows}


def registrar_envio_campanha(cid: int, telefone: str) -> bool:
    """True se foi o primeiro envio desta campanha para o número (evita mandar duas vezes)."""
    import time as _t
    with conexao() as con:
        cur = con.execute(
            "INSERT OR IGNORE INTO campanha_envios (campanha_id, salao_id, telefone, enviado_em) VALUES (?, ?, ?, ?)",
            (int(cid), _sid(), telefone, _t.time()),
        )
        if cur.rowcount:
            con.execute(
                "UPDATE campanhas SET total_enviados = total_enviados + 1, enviada_em = CURRENT_TIMESTAMP "
                "WHERE salao_id = ? AND id = ?", (_sid(), int(cid)),
            )
    return bool(cur.rowcount)
