"""Cliente da Evolution API (Baileys) — instância, QR, envio e presença.

Documentação: https://docs.evolutionfoundation.com.br/evolution-api
Autenticação: header `apikey`.

Cada salão pode ter sua própria instância (nome em saloes.evolution_instance).
"""
from __future__ import annotations

import base64
import contextlib
import logging
import os
import time
from collections import deque
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

log = logging.getLogger("evolution")

URL = os.getenv("EVOLUTION_URL", "http://localhost:8080").rstrip("/")
API_KEY = os.getenv("EVOLUTION_API_KEY", "")
INSTANCE = os.getenv("EVOLUTION_INSTANCE", "barbearia")
WEBHOOK_URL = os.getenv("EVOLUTION_WEBHOOK_URL", "").rstrip("/")
# Segredo do webhook do bot (query/header). Sem valor próprio, reusa a API key.
WEBHOOK_SECRET = (os.getenv("EVOLUTION_WEBHOOK_SECRET") or API_KEY or "").strip()

# Ecos fromMe dos envios da API: (telefone, texto, ts)
_ECO_TTL_SEG = 120
_ecos_envio: deque[tuple[str, str, float]] = deque(maxlen=400)

WEBHOOK_EVENTS = [
    "MESSAGES_UPSERT",
    "CONNECTION_UPDATE",
    "QRCODE_UPDATED",
]

# Cache do QR: o código do WhatsApp expira em ~20s. Reusar por minutos deixa a
# imagem ok visualmente, mas o app responde "não é possível ler o QR".
# Bot e painel são containers separados — grava em /app/dados (volume compartilhado).
_QR_TTL_SEG = 20
_CONNECTING_TRAVADO_SEG = 8 * 60  # connecting sem QR usable → reset
_qr_cache: dict[str, dict[str, Any]] = {}
_connecting_desde: dict[str, float] = {}


def _qr_dir() -> str:
    """Pasta persistente do QR (mesmo volume do SQLite nos dois containers)."""
    import pathlib

    from barbearia import db as _db
    base = pathlib.Path(_db.CAMINHO_BANCO).resolve().parent
    if str(_db.CAMINHO_BANCO) in (":memory:", ""):
        base = pathlib.Path(os.getenv("DADOS_DIR") or "dados").resolve()
    pasta = base / "qr_cache"
    pasta.mkdir(parents=True, exist_ok=True)
    return str(pasta)


def _qr_path(nome: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (nome or "x"))[:60]
    return os.path.join(_qr_dir(), f"{safe}.json")


def _ler_qr_disco(nome: str) -> dict[str, Any] | None:
    caminho = _qr_path(nome)
    try:
        import json
        with open(caminho, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("b64"):
            return data
    except (OSError, ValueError, TypeError):
        return None
    return None


def _gravar_qr_disco(nome: str, b64: str, ts: float) -> None:
    import json
    caminho = _qr_path(nome)
    tmp = f"{caminho}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"b64": b64, "ts": ts}, f)
        os.replace(tmp, caminho)
    except OSError:
        log.debug("Não gravei QR em disco (%s)", nome, exc_info=True)


def _apagar_qr_disco(nome: str) -> None:
    for caminho in (_qr_path(nome), f"{_qr_path(nome)}.tmp"):
        with contextlib.suppress(OSError):
            os.remove(caminho)


def _cache_qr_get(nome: str) -> dict[str, Any] | None:
    mem = _qr_cache.get(nome)
    if mem and mem.get("b64"):
        return mem
    disco = _ler_qr_disco(nome)
    if disco:
        _qr_cache[nome] = disco
        return disco
    return None


def _cache_qr_set(nome: str, b64: str, ts: float | None = None) -> None:
    quando = float(ts if ts is not None else time.time())
    _qr_cache[nome] = {"b64": b64, "ts": quando}
    _gravar_qr_disco(nome, b64, quando)


def _inst(instance: str | None = None) -> str:
    nome = (instance or INSTANCE or "").strip()
    if not nome:
        raise RuntimeError("Nome da instância Evolution vazio.")
    return nome


def _headers() -> dict[str, str]:
    return {"apikey": API_KEY, "Content-Type": "application/json"}


def _tel_digitos(numero: str) -> str:
    return "".join(c for c in str(numero or "") if c.isdigit())


def url_webhook() -> str:
    """URL do webhook com token (se houver segredo)."""
    base = WEBHOOK_URL
    if not base:
        return ""
    if not base.endswith("/webhook"):
        base = f"{base}/webhook"
    if not WEBHOOK_SECRET:
        return base
    partes = urlparse(base)
    qs = dict(parse_qsl(partes.query, keep_blank_values=True))
    qs["apikey"] = WEBHOOK_SECRET
    return urlunparse(partes._replace(query=urlencode(qs)))


def registrar_envio(numero: str, texto: str) -> None:
    """Marca texto recém-enviado para ignorar eco fromMe da Evolution."""
    tel = _tel_digitos(numero)
    txt = (texto or "").strip()
    if not tel or not txt:
        return
    _ecos_envio.append((tel, txt, time.time()))


def eh_eco_envio(numero: str, texto: str) -> bool:
    """True se este fromMe parece eco do que o bot acabou de mandar."""
    tel = _tel_digitos(numero)
    txt = (texto or "").strip()
    if not tel or not txt:
        return False
    agora = time.time()
    while _ecos_envio and agora - _ecos_envio[0][2] > _ECO_TTL_SEG:
        _ecos_envio.popleft()
    for t, mensagem, _ts in _ecos_envio:
        if t == tel and mensagem == txt:
            return True
        # sufixo/prefixo comum em balões partidos
        if t == tel and (txt in mensagem or mensagem in txt) and len(txt) >= 12:
            return True
    return False


def _req(method: str, path: str, **kwargs) -> requests.Response:
    timeout = kwargs.pop("timeout", 30)
    url = f"{URL}{path}"
    r = requests.request(method, url, headers=_headers(), timeout=timeout, **kwargs)
    return r


def pronto(tentativas: int = 30, intervalo: float = 2.0) -> bool:
    """Espera a API responder (útil no boot do compose)."""
    for i in range(tentativas):
        try:
            r = _req("GET", "/", timeout=5)
            if r.status_code < 500:
                return True
        except requests.RequestException:
            pass
        log.info("Evolution ainda não respondeu (%s/%s)…", i + 1, tentativas)
        time.sleep(intervalo)
    return False


def listar_instancias() -> list[dict]:
    r = _req("GET", "/instance/fetchInstances", timeout=15)
    if r.status_code >= 300:
        log.warning("fetchInstances %s: %s", r.status_code, r.text[:200])
        return []
    data = r.json()
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("instance") and [data] or data.get("data") or []
    return []


def instancia_existe(instance: str | None = None) -> bool:
    nome = _inst(instance).lower()
    for item in listar_instancias():
        inst = item.get("instance") if isinstance(item.get("instance"), dict) else item
        n = (inst or {}).get("instanceName") or item.get("name") or item.get("instanceName")
        if n and str(n).lower() == nome:
            return True
    return False


def criar_instancia(instance: str | None = None) -> dict:
    nome = _inst(instance)
    corpo: dict[str, Any] = {
        "instanceName": nome,
        "integration": "WHATSAPP-BAILEYS",
        "qrcode": True,
    }
    wh_url = url_webhook()
    if wh_url:
        corpo["webhook"] = {
            "enabled": True,
            "url": wh_url,
            "byEvents": False,
            "base64": False,
            "events": WEBHOOK_EVENTS,
        }
    r = _req("POST", "/instance/create", json=corpo, timeout=60)
    if r.status_code >= 300:
        raise RuntimeError(f"create instance {r.status_code}: {r.text[:300]}")
    return r.json()


def configurar_webhook(instance: str | None = None) -> None:
    url = url_webhook()
    if not url:
        return
    nome = _inst(instance)
    webhook = {
        "enabled": True,
        "url": url,
        "byEvents": False,
        "base64": False,
        "events": WEBHOOK_EVENTS,
    }
    corpo = {"webhook": webhook}
    r = _req("POST", f"/webhook/set/{nome}", json=corpo, timeout=20)
    if r.status_code >= 300:
        r2 = _req("POST", f"/webhook/set/{nome}", json=webhook, timeout=20)
        if r2.status_code >= 300:
            log.warning(
                "webhook/set %s/%s: %s | %s",
                r.status_code, r2.status_code, r.text[:120], r2.text[:120],
            )
            return
    log.info("Webhook da instância %s → %s", nome, url)


def webhook_ativo(instance: str | None = None) -> bool:
    """True se a Evolution tem webhook ligado apontando para o bot."""
    url = url_webhook()
    if not url:
        return False
    nome = _inst(instance)
    try:
        r = _req("GET", f"/webhook/find/{nome}", timeout=8)
    except requests.RequestException as exc:
        log.warning("webhook/find %s: %s", nome, exc)
        return False
    if r.status_code == 404:
        return False
    if r.status_code >= 300:
        log.warning("webhook/find %s → %s %s", nome, r.status_code, r.text[:120])
        return False
    texto = (r.text or "").strip()
    if not texto or texto == "null":
        return False
    try:
        data = r.json()
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    if data.get("enabled") is False:
        return False
    atual = str(data.get("url") or "").strip()
    if not atual:
        return False
    # aceita com ou sem apikey na query
    base_esp = url.split("?", 1)[0].rstrip("/")
    base_atual = atual.split("?", 1)[0].rstrip("/")
    return base_atual == base_esp


def garantir_webhook(instance: str | None = None) -> bool:
    """Se o webhook sumiu ou aponta errado, cadastra de novo. Devolve se ficou ativo."""
    nome = _inst(instance)
    if webhook_ativo(nome):
        return True
    log.warning("Webhook ausente/errado em %s — recadastrando", nome)
    try:
        configurar_webhook(nome)
    except Exception:  # noqa: BLE001
        log.exception("configurar_webhook %s", nome)
        return False
    return webhook_ativo(nome)


def garantir_instancia(instance: str | None = None) -> None:
    if not API_KEY:
        raise RuntimeError("EVOLUTION_API_KEY não definida")
    nome = _inst(instance)
    if not pronto():
        raise RuntimeError(f"Evolution API inacessível em {URL}")
    if instancia_existe(nome):
        log.info("Instância '%s' já existe", nome)
        configurar_webhook(nome)
        return
    log.info("Criando instância '%s'…", nome)
    criar_instancia(nome)
    configurar_webhook(nome)


def estado_conexao(instance: str | None = None) -> str:
    """Retorna open | close | connecting | unknown."""
    nome = _inst(instance)
    try:
        r = _req("GET", f"/instance/connectionState/{nome}", timeout=8)
    except requests.RequestException as exc:
        log.warning("connectionState: %s", exc)
        return "unknown"
    if r.status_code == 404:
        return "missing"
    if r.status_code >= 300:
        return "unknown"
    data = r.json() or {}
    inst = data.get("instance") or data
    return str(inst.get("state") or data.get("state") or "unknown").lower()


def numero_conectado(instance: str | None = None) -> str | None:
    """Número do WhatsApp que escaneou o QR (ownerJid da instância)."""
    nome = _inst(instance).lower()
    for item in listar_instancias():
        inst = item.get("instance") if isinstance(item.get("instance"), dict) else item
        n = (inst or {}).get("instanceName") or item.get("name") or item.get("instanceName")
        if not n or str(n).lower() != nome:
            continue
        jid = (
            item.get("ownerJid")
            or (inst or {}).get("ownerJid")
            or item.get("owner")
            or (inst or {}).get("owner")
            or item.get("number")
            or (inst or {}).get("number")
            or ""
        )
        tel = extrair_telefone(str(jid)) if jid else None
        if not tel and jid:
            tel = "".join(c for c in str(jid).split("@")[0] if c.isdigit()) or None
        return tel or None
    return None


def conectar(instance: str | None = None) -> dict:
    """Inicia conexão / renova QR."""
    nome = _inst(instance)
    r = _req("GET", f"/instance/connect/{nome}", timeout=30)
    if r.status_code >= 300:
        log.warning("connect %s: %s", r.status_code, r.text[:200])
        return {}
    return r.json() if r.content else {}


def codigo_pareamento(numero: str, instance: str | None = None) -> str:
    """Código de 8 letras para conectar SEM escanear QR (WhatsApp > Aparelhos conectados >
    Conectar com número de telefone). Útil quando o dono só tem o celular na mão."""
    nome = _inst(instance)
    num = "".join(ch for ch in str(numero or "") if ch.isdigit())
    if len(num) < 12:
        return ""
    r = _req("GET", f"/instance/connect/{nome}?number={num}", timeout=30)
    if r.status_code >= 300:
        log.warning("pairing code %s: %s", r.status_code, r.text[:200])
        return ""
    try:
        dados = r.json() if r.content else {}
    except ValueError:
        return ""
    cod = str(dados.get("pairingCode") or dados.get("code_pairing") or "").strip()
    return cod if 6 <= len(cod) <= 12 else ""


def _limpar_qr_cache(instance: str | None = None) -> None:
    nome = _inst(instance)
    _qr_cache.pop(nome, None)
    _apagar_qr_disco(nome)
    _connecting_desde.pop(nome, None)


def _extrair_b64(data: dict | None) -> str:
    b64 = (data or {}).get("base64") or ""
    return b64 if isinstance(b64, str) else ""


def marcar_connecting(instance: str | None = None) -> None:
    """Marca desde quando a sessão está em connecting (para detectar travamento)."""
    nome = _inst(instance)
    _connecting_desde.setdefault(nome, time.time())


def limpar_connecting(instance: str | None = None) -> None:
    _connecting_desde.pop(_inst(instance), None)


def connecting_travado(instance: str | None = None, *, limite_seg: float | None = None) -> bool:
    """True se ficou connecting tempo demais sem QR usable / sem open."""
    nome = _inst(instance)
    limite = float(limite_seg if limite_seg is not None else _CONNECTING_TRAVADO_SEG)
    desde = _connecting_desde.get(nome)
    if desde is None:
        return False
    return (time.time() - float(desde)) >= limite


def obter_qr_base64(instance: str | None = None, *, forcar: bool = False) -> tuple[str, int | None]:
    """Devolve (base64, idade_em_segundos). Reusa o mesmo QR só até ~20s."""
    nome = _inst(instance)
    agora = time.time()
    cached = _cache_qr_get(nome)
    if (
        not forcar
        and cached
        and cached.get("b64")
        and (agora - float(cached["ts"])) < _QR_TTL_SEG
    ):
        idade = int(agora - float(cached["ts"]))
        return str(cached["b64"]), idade

    # Connecting: reusa o QR do volume só enquanto ainda está dentro do TTL.
    # Antes reusávamos para sempre em connecting — a imagem ficava "ok", mas o
    # WhatsApp já tinha invalidado o código ("não é possível").
    if not forcar:
        try:
            st = (estado_conexao(nome) or "").lower()
        except Exception:  # noqa: BLE001
            st = "unknown"
        if st == "connecting":
            marcar_connecting(nome)
            if cached and cached.get("b64"):
                idade = int(agora - float(cached["ts"]))
                if idade < _QR_TTL_SEG:
                    return str(cached["b64"]), max(idade, 0)
            # sem QR ou QR vencido → connect novo e grava no volume compartilhado
            forcar = True

    data = conectar(nome)
    b64 = _extrair_b64(data)
    if not b64:
        if forcar:
            _limpar_qr_cache(nome)
        return "", None
    _cache_qr_set(nome, b64, agora)
    marcar_connecting(nome)
    return b64, 0


def logout(instance: str | None = None) -> None:
    nome = _inst(instance)
    _limpar_qr_cache(nome)
    try:
        r = _req("DELETE", f"/instance/logout/{nome}", timeout=30)
        if r.status_code >= 300:
            log.warning("logout %s: %s", r.status_code, r.text[:200])
        else:
            time.sleep(1)
    except requests.RequestException as exc:
        log.warning("logout: %s", exc)


def apagar_instancia(instance: str | None = None) -> None:
    """Remove a instância na Evolution (limpa sessão Baileys corrompida/401)."""
    nome = _inst(instance)
    _limpar_qr_cache(nome)
    try:
        r = _req("DELETE", f"/instance/delete/{nome}", timeout=40)
        if r.status_code >= 300 and r.status_code != 404:
            log.warning("delete instance %s: %s", r.status_code, r.text[:200])
        else:
            time.sleep(1)
    except requests.RequestException as exc:
        log.warning("delete instance: %s", exc)


def reiniciar_conexao(instance: str | None = None) -> bool:
    """Reinicia SÓ o socket da instância (sem logout, sem apagar chaves): a sessão pareada continua válida."""
    nome = _inst(instance)
    for metodo in ("POST", "PUT"):
        try:
            r = _req(metodo, f"/instance/restart/{nome}", timeout=30)
        except requests.RequestException as exc:
            log.warning("restart %s: %s", nome, exc)
            return False
        if r.status_code < 300:
            return True
        if r.status_code not in (404, 405):
            log.warning("restart %s -> %s %s", nome, r.status_code, (r.text or "")[:160])
            return False
    return False


def reiniciar_qr(instance: str | None = None) -> dict:
    """QR novo de verdade: logout + apaga instância + recria + connect.

    Só logout deixava a sessão presa em ``connecting`` (401 Unauthorized do
    WhatsApp) com QR que não lia. Apagar a instância limpa as chaves Baileys.
    """
    nome = _inst(instance)
    _limpar_qr_cache(nome)
    if estado_conexao(nome) != "missing":
        logout(nome)
        apagar_instancia(nome)
    garantir_instancia(nome)
    data = conectar(nome)
    b64 = _extrair_b64(data)
    if b64:
        _cache_qr_set(nome, b64)
        marcar_connecting(nome)
    return data


def status_para_painel(instance: str | None = None) -> dict:
    """Formato esperado pelo painel: conectado, temQr, erro, idadeQrSegundos."""
    nome = _inst(instance)
    try:
        st = estado_conexao(nome)
    except Exception as exc:  # noqa: BLE001
        return {"conectado": False, "temQr": False, "erro": str(exc)}

    if st == "missing":
        try:
            garantir_instancia(nome)
            st = estado_conexao(nome)
        except Exception as exc:  # noqa: BLE001
            return {"conectado": False, "temQr": False, "erro": str(exc)}

    if st == "open":
        _limpar_qr_cache(nome)
        limpar_connecting(nome)
        return {
            "conectado": True,
            "temQr": False,
            "estado": st,
            "numero": numero_conectado(nome),
            "instance": nome,
        }

    if st == "unknown":
        return {"conectado": False, "temQr": False, "erro": f"Evolution sem resposta em {URL}"}

    if st == "connecting":
        marcar_connecting(nome)

    if (st or "").lower() in ("close", "closed"):
        numero = numero_conectado(nome)
        if numero:  # já pareado: a conexão volta sozinha, o painel não deve disparar connect
            return {"conectado": False, "temQr": False, "estado": st, "instance": nome,
                    "pareado": True, "numero": numero}

    b64, idade = obter_qr_base64(nome)
    return {
        "conectado": False,
        "temQr": bool(b64),
        "estado": st,
        "idadeQrSegundos": idade,
        "instance": nome,
    }


def qr_png_bytes(instance: str | None = None) -> bytes | None:
    b64, _idade = obter_qr_base64(instance)
    if not b64:
        return None
    if "," in b64:
        b64 = b64.split(",", 1)[1]
    try:
        return base64.b64decode(b64)
    except Exception:  # noqa: BLE001
        log.exception("QR base64 inválido")
        return None


class ErroEnvio(Exception):
    """Falha ao mandar mensagem no WhatsApp (conexão/API)."""


def enviar_texto(numero: str, texto: str, instance: str | None = None) -> None:
    """Envia texto; se a sessão oscilar, tenta religar e reenviar 1–2 vezes."""
    nome = _inst(instance)
    numero = "".join(c for c in str(numero) if c.isdigit())
    corpo = {"number": numero, "text": texto}
    ultimo = ""
    for tentativa in range(3):
        try:
            r = _req("POST", f"/message/sendText/{nome}", json=corpo, timeout=30)
        except requests.RequestException as exc:
            ultimo = str(exc)
            log.error("sendText rede: %s", exc)
            time.sleep(1.2 + tentativa)
            continue
        if r.status_code < 300:
            registrar_envio(numero, texto)
            return
        ultimo = f"{r.status_code}: {r.text[:300]}"
        log.error("sendText %s", ultimo)
        baixo = (r.text or "").lower()
        if r.status_code in (400, 401, 404, 408, 500, 502, 503) and any(
            x in baixo for x in ("connection closed", "1006", "not connected", "close", "connecting")
        ):
            st = estado_conexao(nome)
            log.warning("WhatsApp %s estado=%s — religando antes de reenviar", nome, st)
            # connecting: novo connect() piora o flap; deixa a outbox esperar.
            if (st or "").lower() == "connecting":
                raise ErroEnvio(ultimo or f"estado={st}")
            # Quem reconecta é só o watchdog (com espera crescente). Aqui nada de connect:
            # a mensagem vai para a fila e sai quando a sessão voltar.
            raise ErroEnvio(ultimo or f"estado={st}")
            time.sleep(0.8 + tentativa)
            continue
        break
    raise ErroEnvio(ultimo or "falha ao enviar WhatsApp")


def digitando(numero: str, delay_ms: int = 2000, instance: str | None = None) -> None:
    nome = _inst(instance)
    numero = "".join(c for c in str(numero) if c.isdigit())
    corpo = {"number": numero, "presence": "composing", "delay": max(500, int(delay_ms))}
    try:
        r = _req("POST", f"/chat/sendPresence/{nome}", json=corpo, timeout=15)
        if r.status_code >= 300:
            corpo2 = {"number": numero, "options": {"delay": corpo["delay"], "presence": "composing"}}
            r2 = _req("POST", f"/chat/sendPresence/{nome}", json=corpo2, timeout=15)
            if r2.status_code >= 300:
                log.debug("sendPresence %s/%s", r.status_code, r2.status_code)
    except requests.RequestException as exc:
        log.debug("sendPresence: %s", exc)


def extrair_telefone(remote_jid: str) -> str | None:
    """Converte JID WhatsApp em número. Ignora grupos e status."""
    if not remote_jid:
        return None
    jid = remote_jid.split(":")[0]
    if jid.endswith("@g.us") or jid == "status@broadcast" or "@lid" in jid:
        return None
    if "@s.whatsapp.net" in jid:
        return jid.split("@", 1)[0]
    if "@" not in jid and jid.isdigit():
        return jid
    return None


def extrair_texto_mensagem(message: dict | None, message_type: str | None = None) -> str | None:
    """Extrai texto útil do payload Baileys / Evolution."""
    if not message:
        return None
    # Mensagem temporária / visualização única / editada vem embrulhada
    for embrulho in ("ephemeralMessage", "viewOnceMessage", "viewOnceMessageV2",
                     "viewOnceMessageV2Extension", "documentWithCaptionMessage"):
        dentro = (message.get(embrulho) or {}).get("message")
        if isinstance(dentro, dict):
            return extrair_texto_mensagem(dentro, None)
    edit = (message.get("editedMessage") or {}).get("message") or {}
    novo = (edit.get("protocolMessage") or {}).get("editedMessage")
    if isinstance(novo, dict):
        return extrair_texto_mensagem(novo, None)
    if message.get("reactionMessage") or message.get("protocolMessage"):
        return None  # reação 👍 / apagou mensagem: não é pedido
    if message.get("conversation"):
        return str(message["conversation"]).strip()
    ext = message.get("extendedTextMessage") or {}
    if ext.get("text"):
        return str(ext["text"]).strip()
    if message.get("imageMessage") or message_type == "imageMessage":
        cap = (message.get("imageMessage") or {}).get("caption")
        return (cap or "").strip() or "[o cliente mandou uma foto; peça com jeito para escrever]"
    if message.get("audioMessage") or message.get("pttMessage") or message_type in (
        "audioMessage",
        "pttMessage",
    ):
        return "[o cliente mandou um áudio que você não consegue ouvir; peça com jeito para escrever]"
    if message.get("videoMessage"):
        cap = (message.get("videoMessage") or {}).get("caption")
        return (cap or "").strip() or "[o cliente mandou um vídeo; peça com jeito para escrever]"
    if message.get("locationMessage") or message.get("liveLocationMessage"):
        return "[o cliente mandou a localização dele; se for pra saber como chegar, passe o endereço]"
    if message.get("contactMessage") or message.get("contactsArrayMessage"):
        return "[o cliente mandou um contato; pergunte com jeito se quer marcar para essa pessoa]"
    if message.get("documentMessage"):
        return "[o cliente mandou um arquivo; peça com jeito para escrever]"
    if message.get("stickerMessage"):
        return "[o cliente mandou um figurinha; responda de forma natural]"
    btn = message.get("buttonsResponseMessage") or message.get("templateButtonReplyMessage") or {}
    if btn.get("selectedDisplayText") or btn.get("selectedId"):
        return str(btn.get("selectedDisplayText") or btn.get("selectedId")).strip()
    lst = message.get("listResponseMessage") or {}
    if lst.get("title") or (lst.get("singleSelectReply") or {}).get("selectedRowId"):
        return str(
            lst.get("title") or (lst.get("singleSelectReply") or {}).get("selectedRowId")
        ).strip()
    return None


def instancia_do_payload(payload: dict | None) -> str | None:
    """Nome da instância no webhook Evolution."""
    if not isinstance(payload, dict):
        return None
    for chave in ("instance", "instanceName", "Instance"):
        val = payload.get(chave)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict):
            n = val.get("instanceName") or val.get("name")
            if n:
                return str(n).strip()
    data = payload.get("data")
    if isinstance(data, dict):
        for chave in ("instance", "instanceName"):
            val = data.get(chave)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None
