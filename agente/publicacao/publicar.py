"""Publicador do @homemurbano.store (API do Instagram).

Aceita os dois tipos de token: o do login do Instagram (começa com "IG", usa
graph.instagram.com) e o do login do Facebook (usa graph.facebook.com).

Uso: python3 agente/publicacao/publicar.py agenda-AAAA-MM-DD.json [--seco]
  --seco  só mostra o que publicaria, não chama a API de publicação.

Regras (AGENTS.md, seções 4 e 7.3):
- nada sai antes de `veto_ate`;
- item vetado em vetos.md (pelo id, por "SEMANA" ou por "SEMANA AAAA-MM-DD") não sai;
- item sem arquivos, sem revisão aprovada ou com [FALTA INFORMAÇÃO] não sai;
- item que já está em publicados.json não sai de novo (evita post duplicado);
- item com horário vencido há mais de 6h não sai;
- cada URL do GitHub Pages precisa responder 200 antes;
- o token nunca é impresso.
Só usa a biblioteca padrão do Python.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BRT = timezone(timedelta(hours=-3))  # Brasília, sem horário de verão
VERSAO = "v24.0"
PUB = Path(__file__).resolve().parent          # agente/publicacao
RAIZ = PUB.parent                              # agente/
ARQ_PUBLICADOS = PUB / "publicados.json"
ARQ_VETOS = PUB / "vetos.md"
ATRASO_MAX = timedelta(hours=6)
TITULO_LEGENDA = "## Legenda pronta (copiar daqui)"


def log(msg):
    print(f"[{datetime.now(BRT):%d/%m %H:%M}] {msg}", flush=True)


def token():
    return (os.environ.get("IG_ACCESS_TOKEN") or os.environ.get("IG_ACESS_TOKEN") or "").strip()


def servidor():
    host = "graph.instagram.com" if token().startswith("IG") else "graph.facebook.com"
    return f"https://{host}/{VERSAO}"


def mascarar(texto):
    t = token()
    texto = re.sub(r"access_token=[^&\s\"']+", "access_token=***", str(texto))
    return texto.replace(t, "***") if t else texto


def ler_json(caminho, padrao):
    return json.loads(caminho.read_text(encoding="utf-8-sig")) if caminho.exists() else padrao


def gravar_publicados(dados):
    tmp = ARQ_PUBLICADOS.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(ARQ_PUBLICADOS)


def data(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=BRT)


# ---------- conferências ----------
def vetos(semana):
    """Devolve (semana_vetada, ids_vetados). Linhas como "- 2026-12-14-feed" ou "- SEMANA 2026-12-14"."""
    if not ARQ_VETOS.exists():
        return False, set()
    inicio = semana.split(" ")[0] if semana else ""
    ids, sem = set(), False
    for linha in ARQ_VETOS.read_text(encoding="utf-8-sig").splitlines():
        partes = linha.strip().lstrip("-*").strip().split()
        if not partes or partes[0].startswith("#"):
            continue
        if partes[0].upper() == "SEMANA":
            if len(partes) == 1 or partes[1] == inicio:
                sem = True
        else:
            ids.add(partes[0])
    return sem, ids


def revisao_ok(rel):
    if not rel:
        return "sem arquivo de revisão"
    p = RAIZ / rel
    if not p.exists():
        return f"revisão não encontrada ({rel})"
    t = p.read_text(encoding="utf-8-sig")
    if "[x] Aprovado para entrega" not in t:
        return "revisão não aprovada"
    depois = t.split("Resultado:", 1)[1] if "Resultado:" in t else ""
    if "[FALTA INFORMAÇÃO]" in depois:
        return "revisão com [FALTA INFORMAÇÃO]"
    return ""


def legenda(rel):
    p = RAIZ / rel
    if not p.exists():
        raise ValueError(f"legenda não encontrada ({rel})")
    t = p.read_text(encoding="utf-8-sig")
    if TITULO_LEGENDA not in t:
        raise ValueError(f'legenda sem o título "{TITULO_LEGENDA}" ({rel})')
    texto = t.split(TITULO_LEGENDA, 1)[1]
    texto = re.split(r"\n## ", texto, maxsplit=1)[0].strip()
    if not texto:
        raise ValueError(f"legenda vazia ({rel})")
    if "[FALTA" in texto:
        raise ValueError("legenda com [FALTA INFORMAÇÃO]")
    return texto


def url_ok(url):
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "publicador-homem-urbano"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200
    except Exception:
        return False


# ---------- API ----------
def api(metodo, rota, params=None):
    params = dict(params or {})
    params["access_token"] = token()
    dados = urllib.parse.urlencode(params).encode()
    url = f"{servidor()}/{rota}"
    if metodo == "GET":
        req = urllib.request.Request(f"{url}?{dados.decode()}")
    else:
        req = urllib.request.Request(url, data=dados, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        corpo = e.read().decode(errors="replace")
        raise RuntimeError(mascarar(f"HTTP {e.code} em {rota}: {corpo[:400]}")) from None
    except urllib.error.URLError as e:
        raise RuntimeError(mascarar(f"falha de rede em {rota}: {e.reason}")) from None


def esperar(container_id, limite=600):
    for _ in range(0, limite, 5):
        st = api("GET", container_id, {"fields": "status_code,status"})
        if st.get("status_code") == "FINISHED":
            return
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"mídia recusada pela Meta: {st.get('status')}")
        time.sleep(5)
    raise RuntimeError("a Meta demorou demais para processar a mídia")


def publicar(ig, item, urls, texto):
    tipo = item["tipo"]
    if tipo == "story":
        c = api("POST", f"{ig}/media", {"media_type": "STORIES", "image_url": urls[0]})
        esperar(c["id"])
        cid = c["id"]
    elif tipo == "reels":
        c = api("POST", f"{ig}/media", {"media_type": "REELS", "video_url": urls[0], "caption": texto, "share_to_feed": "true"})
        esperar(c["id"], 900)
        cid = c["id"]
    else:  # carrossel
        filhos = []
        for u in urls:
            f = api("POST", f"{ig}/media", {"is_carousel_item": "true", "image_url": u})
            filhos.append(f["id"])
        for f in filhos:
            esperar(f)
        c = api("POST", f"{ig}/media", {"media_type": "CAROUSEL", "children": ",".join(filhos), "caption": texto})
        esperar(c["id"])
        cid = c["id"]
    pub = api("POST", f"{ig}/media_publish", {"creation_id": cid})
    link = ""
    try:
        link = api("GET", pub["id"], {"fields": "permalink"}).get("permalink", "")
    except Exception:
        pass
    return pub["id"], link


# ---------- principal ----------
def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    seco = "--seco" in sys.argv
    if not args:
        print(__doc__)
        return 2
    arq = Path(args[0])
    if not arq.is_absolute() and not arq.exists():
        arq = PUB / arq
    agenda = json.loads(arq.read_text(encoding="utf-8-sig"))
    agora = datetime.now(BRT)
    base = agenda["base_url"].rstrip("/") + "/"
    log(f"Agenda {arq.name} ({agenda.get('semana', '')}){' — SIMULAÇÃO' if seco else ''}")

    veto_ate = data(agenda["veto_ate"])
    if agora < veto_ate:
        log(f"Janela de veto aberta até {veto_ate:%d/%m %H:%M}. Nada publicado.")
        return 0

    ig = os.environ.get("IG_USER_ID", "")
    if not seco and (not token() or not ig):
        log("ERRO: faltam IG_ACCESS_TOKEN e/ou IG_USER_ID no ambiente. Nada publicado.")
        return 1

    semana_vetada, ids_vetados = vetos(agenda.get("semana", ""))
    publicados = ler_json(ARQ_PUBLICADOS, {})
    erros = 0
    for item in sorted(agenda["itens"], key=lambda i: data(i["quando"])):
        iid, quando = item["id"], data(item["quando"])
        if iid in publicados:
            continue
        if quando > agora:
            log(f"AGUARDANDO {iid} ({quando:%d/%m %H:%M})")
            continue
        if agora - quando > ATRASO_MAX:
            log(f"RETIDO {iid}: horário passou há mais de 6h, não publica atrasado")
            continue
        if semana_vetada or iid in ids_vetados:
            log(f"RETIDO {iid}: vetado em vetos.md")
            continue
        if "[FALTA" in str(item.get("status", "")):
            log(f"RETIDO {iid}: status {item['status']}")
            continue
        motivo = revisao_ok(item.get("revisao"))
        arquivos = item.get("arquivos") or []
        if not motivo and not arquivos:
            motivo = "sem arquivos"
        if not motivo and item["tipo"] == "carrossel" and not 2 <= len(arquivos) <= 10:
            motivo = f"carrossel com {len(arquivos)} telas (precisa de 2 a 10)"
        if not motivo and item["tipo"] not in ("carrossel", "story", "reels"):
            motivo = f"tipo desconhecido: {item['tipo']}"
        texto = ""
        if not motivo and item["tipo"] in ("carrossel", "reels"):
            try:
                texto = legenda(item.get("legenda", ""))
            except ValueError as e:
                motivo = str(e)
        urls = [base + a.lstrip("/") for a in arquivos]
        if not motivo:
            fora = [u for u in urls if not url_ok(u)]
            if fora:
                motivo = "arquivo fora do ar: " + ", ".join(fora)
        if motivo:
            log(f"RETIDO {iid}: {motivo}")
            continue
        if seco:
            log(f"PUBLICARIA {iid} ({item['tipo']}, {len(urls)} arquivo(s))")
            continue
        try:
            log(f"Publicando {iid} ({item['tipo']}, {len(urls)} arquivo(s))...")
            media_id, link = publicar(ig, item, urls, texto)
            publicados[iid] = {"media_id": media_id, "link": link, "quando": datetime.now(BRT).isoformat(timespec="seconds")}
            gravar_publicados(publicados)
            log(f"OK {iid}: {link or media_id}")
        except Exception as e:
            erros += 1
            log(f"ERRO {iid}: {mascarar(e)}")
    return 1 if erros else 0


if __name__ == "__main__":
    sys.exit(main())
