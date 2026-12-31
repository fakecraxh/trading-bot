"""
Pump.fun-Bot mit VIRTUELLEM Geld (100 $ Spielgeld), extrem riskante Strategie.
Durchsucht die meistgehandelten und die neuesten Pump.fun-Coins (Daten: GeckoTerminal).
KEIN Wallet, KEIN Schlüssel: Echte Käufe sind unmöglich.
"""
import csv, json, os, re, time, urllib.error, urllib.request
from datetime import datetime, timezone

# ---------- EINSTELLUNGEN ----------
STARTGELD = 100.0
SEITEN = {"dexes/pumpswap/pools": 6, "dexes/pump-fun/pools": 4, "new_pools": 3}  # je 20 Coins
MAX_POS = 5              # höchstens 5 Coins gleichzeitig
EINSATZ = 0.15           # 15 % vom Gesamtwert je Coin
MIN_LIQUIDITAET = 10000  # Dollar im Topf, sonst kommt man nicht mehr raus
MIN_VOLUMEN_1H = 20000
MIN_ALTER_MIN = 10
STOP = 0.30              # raus bei -30 %
NACHZIEH_AB = 0.50       # ab +50 % ...
NACHZIEH = 0.25          # ... raus, wenn 25 % vom Hoch verloren sind
MAX_STUNDEN = 6
KOSTEN = 0.02            # Annahme: 2 % Gebühr und Schlupf je Kauf/Verkauf
MINUTEN = float(os.environ.get("MINUTEN", "8"))
PAUSE = 2.5              # Sekunden zwischen Abfragen (Limit der kostenlosen Daten)
# -----------------------------------
API = "https://api.geckoterminal.com/api/v2/networks/solana/"
STAND, TRADES, BERICHT = "pump_stand.json", "pump_trades.csv", "PUMP_BERICHT.md"


def hole(pfad):
    letzter = None
    for versuch in range(4):
        time.sleep(PAUSE)
        try:
            req = urllib.request.Request(API + pfad, headers={
                "accept": "application/json", "User-Agent": "uebungs-bot"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)["data"]
        except Exception as f:
            letzter = f
            if isinstance(f, urllib.error.HTTPError) and f.code == 404:
                break
            time.sleep(15 * (versuch + 1))
    print(f"Abfrage fehlgeschlagen ({pfad[:40]}): {letzter}")
    return None


def zahl(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def lies(p):
    a = p["attributes"]
    m5 = (a.get("transactions") or {}).get("m5") or {}
    ae = a.get("price_change_percentage") or {}
    try:
        alter = (time.time() - datetime.fromisoformat(
            a["pool_created_at"].replace("Z", "+00:00")).timestamp()) / 60
    except (KeyError, AttributeError, ValueError):
        alter = 0
    token = p["relationships"]["base_token"]["data"]["id"].split("_", 1)[-1]
    name = re.sub(r"[^\w ]", "", (a.get("name") or "").split(" / ")[0]).strip()[:20]
    return dict(pool=a["address"], token=token, name=name or token[:6],
                preis=zahl(a.get("base_token_price_usd")), liq=zahl(a.get("reserve_in_usd")),
                vol=zahl((a.get("volume_usd") or {}).get("h1")), alter=alter,
                m5=zahl(ae.get("m5")), h1=zahl(ae.get("h1")),
                kaeufer=zahl(m5.get("buyers")), verkaeufer=zahl(m5.get("sellers")))


# ---------- AGENT 1: SCANNER ----------
def scanner():
    funde = {}
    for pfad, seiten in SEITEN.items():
        for s in range(1, seiten + 1):
            daten = hole(f"{pfad}?page={s}")
            if not daten:
                break
            for p in daten:
                c = lies(p)
                if c["token"].endswith("pump"):     # Kennzeichen der Pump.fun-Coins
                    funde[c["pool"]] = c
    return funde


# ---------- AGENT 2: ANALYST ----------
def analyst(c):
    return (c["preis"] > 0 and c["liq"] >= MIN_LIQUIDITAET and c["vol"] >= MIN_VOLUMEN_1H
            and c["alter"] >= MIN_ALTER_MIN and 3 <= c["m5"] <= 40 and c["h1"] >= 10
            and c["verkaeufer"] >= 5            # man kann offenbar auch verkaufen
            and c["kaeufer"] > c["verkaeufer"])


# ---------- AGENT 3: HÄNDLER (nur virtuell) ----------
def erloes(menge, preis, liq):
    """Wenig Geld im Topf = man bekommt beim Verkauf viel weniger"""
    wert, topf = menge * preis, liq / 2
    return wert * topf / (topf + wert) * (1 - KOSTEN) if topf > 0 else 0.0


def jetzt():
    return time.time()


def zeit(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%d.%m.%Y %H:%M UTC")


def kaufe(s, c, betrag):
    topf = c["liq"] / 2
    menge = betrag * (1 - KOSTEN) / c["preis"] * topf / (topf + betrag)
    s["geld"] -= betrag
    s["pos"][c["pool"]] = dict(name=c["name"], token=c["token"], menge=menge, kosten=betrag,
                               einstieg=c["preis"], hoch=c["preis"], seit=jetzt(),
                               gesehen=jetzt(), wert=erloes(menge, c["preis"], c["liq"]))
    s["gehandelt"][c["token"]] = jetzt()
    return [zeit(jetzt()), c["name"], c["token"], "KAUF", round(betrag, 2), "", ""]


def verkaufe(s, pool, geld, grund):
    p = s["pos"].pop(pool)
    s["geld"] += geld
    g = geld - p["kosten"]
    s["fertig"].append([p["name"], round(g, 2), round(g / p["kosten"] * 100, 1)])
    return [zeit(jetzt()), p["name"], p["token"], "VERKAUF", round(geld, 2), round(g, 2), grund]


# ---------- AGENT 4: RISIKO-CHEF ----------
def pruefe_positionen(s):
    if not s["pos"]:
        return []
    daten = hole("pools/multi/" + ",".join(s["pos"]))
    if daten is None:
        return []
    kurse, trades = {c["pool"]: c for c in map(lies, daten)}, []
    for pool, p in list(s["pos"].items()):
        c, alt = kurse.get(pool), jetzt() - p["seit"]
        if not c or c["preis"] <= 0:
            if jetzt() - p["gesehen"] > 6 * 3600:
                trades.append(verkaufe(s, pool, 0.0, "Coin verschwunden"))
            continue
        p["gesehen"], p["hoch"] = jetzt(), max(p["hoch"], c["preis"])
        p["wert"] = erloes(p["menge"], c["preis"], c["liq"])
        grund = None
        if c["preis"] <= p["einstieg"] * (1 - STOP):
            grund = "Stop"
        elif c["liq"] < MIN_LIQUIDITAET / 4:
            grund = "Topf fast leer"
        elif p["hoch"] >= p["einstieg"] * (1 + NACHZIEH_AB) and c["preis"] <= p["hoch"] * (1 - NACHZIEH):
            grund = "Gewinn gesichert"
        elif alt > MAX_STUNDEN * 3600:
            grund = "Zeit abgelaufen"
        if grund:
            trades.append(verkaufe(s, pool, p["wert"], grund))
    return trades


def gesamt(s):
    return s["geld"] + sum(p["wert"] for p in s["pos"].values())


def kaufrunde(s, funde):
    trades = []
    s["gehandelt"] = {k: v for k, v in s["gehandelt"].items() if jetzt() - v < 86400}
    gute = sorted((c for c in funde.values() if analyst(c)), key=lambda c: -c["vol"])
    for c in gute:
        betrag = min(gesamt(s) * EINSATZ, s["geld"])
        if len(s["pos"]) >= MAX_POS or betrag < 1:
            break
        if c["token"] not in s["gehandelt"]:        # jeden Coin höchstens 1x am Tag
            trades.append(kaufe(s, c, betrag))
    return trades, len(gute)


def tagesspanne(verlauf):
    """beste und schlechteste Veränderung über ungefähr 24 Stunden"""
    v, j = [], 0
    for t, w in verlauf:
        while verlauf[j + 1][0] <= t - 86400 if j + 1 < len(verlauf) else False:
            j += 1
        if verlauf[j][0] <= t - 86400 and verlauf[j][1] > 0:
            v.append((w / verlauf[j][1] - 1) * 100)
    return (max(v), min(v)) if v else None


def bericht(s, anzahl, gute):
    wert, f = gesamt(s), s["fertig"]
    z = ["# Pump.fun-Bot – virtuelles Geld", "",
         f"Stand: {zeit(jetzt())}, gestartet {zeit(s['start'])}", "",
         f"- **Bot:** {wert:.2f} $ von {STARTGELD:.0f} $ ({(wert/STARTGELD-1)*100:+.2f} %)",
         f"- **Freies Geld:** {s['geld']:.2f} $",
         f"- **Zuletzt durchsucht:** {anzahl} Pump.fun-Coins, davon {gute} mit Kaufsignal"]
    if wert < 5:
        z.append("- **PLEITE:** Das Spielgeld ist praktisch weg.")
    z += ["", "## Offene Positionen", ""]
    z += [f"- {p['name']}: Einsatz {p['kosten']:.2f} $, jetzt {p['wert']:.2f} $"
          for p in s["pos"].values()] or ["- keine"]
    z += ["", "## Bilanz", "",
          f"- Abgeschlossene Trades: {len(f)}, davon mit Gewinn: {sum(x[1] > 0 for x in f)}"]
    if f:
        b, l = max(f, key=lambda x: x[2]), min(f, key=lambda x: x[2])
        z += [f"- Bester Trade: {b[0]} {b[2]:+.1f} % ({b[1]:+.2f} $)",
              f"- Schlechtester Trade: {l[0]} {l[2]:+.1f} % ({l[1]:+.2f} $)"]
    sp = tagesspanne(s["verlauf"])
    z.append(f"- Bester Tag: {sp[0]:+.1f} %, schlechtester Tag: {sp[1]:+.1f} %" if sp
             else "- Bester/schlechtester Tag: erst nach 24 Stunden")
    z += ["", "Kein Tipp zum Kaufen. Kursdaten: [GeckoTerminal](https://www.geckoterminal.com)"]
    return "\n".join(z) + "\n"


def main():
    s = json.load(open(STAND)) if os.path.exists(STAND) else dict(
        geld=STARTGELD, pos={}, start=jetzt(), gehandelt={}, fertig=[], verlauf=[])
    ende, trades, anzahl, gute, naechster = jetzt() + MINUTEN * 60, [], 0, 0, 0
    while True:
        trades += pruefe_positionen(s)
        if jetzt() >= naechster:
            funde = scanner()
            if funde:
                neu, gute = kaufrunde(s, funde)
                trades += neu
                anzahl = len(funde)
            naechster = jetzt() + 240
        if jetzt() + 45 > ende:
            break
        time.sleep(45)
    if not anzahl:
        raise SystemExit("Keine Pump.fun-Daten bekommen.")
    s["verlauf"].append([int(jetzt()), round(gesamt(s), 2)])
    neu = not os.path.exists(TRADES)
    with open(TRADES, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if neu:
            w.writerow(["Zeit", "Coin", "Adresse", "Aktion", "Betrag", "Gewinn", "Grund"])
        w.writerows(trades)
    text = bericht(s, anzahl, gute)
    open(BERICHT, "w", encoding="utf-8").write(text)
    json.dump(s, open(STAND, "w"), indent=1)
    print(text)


if __name__ == "__main__":
    main()
