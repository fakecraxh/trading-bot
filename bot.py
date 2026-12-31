"""
Übungs-Trading-Bot mit VIRTUELLEM Geld.
Holt echte Tageskurse (Kraken, öffentlich, ohne Konto und ohne Schlüssel).
Er kann KEINE echten Käufe auslösen: Es gibt keinen Zugang zu einem Börsenkonto.

Start:  python bot.py          -> normaler Tageslauf
        python bot.py test     -> nur Rückblick-Test auf alten Kursen
"""
import csv, json, os, sys, time, urllib.request
from datetime import datetime, timezone

# ---------- EINSTELLUNGEN (hier darfst du ändern) ----------
STARTGELD = 1000.0                          # virtuelle Euro
COINS = {"Bitcoin": "XBTEUR", "Ethereum": "ETHEUR"}
KURZ, LANG = 20, 50                         # Durchschnitte in Tagen
RISIKO_PRO_TRADE = 0.01                     # höchstens ca. 1 % Verlust je Trade geplant
MAX_ANTEIL = 0.40                           # höchstens 40 % des Geldes je Coin
STOP_ATR = 2.0                              # Stop = 2 x normale Tagesschwankung
NOTBREMSE = 0.15                            # ab 15 % Minus vom Höchststand: keine Käufe
GEBUEHR = 0.004                             # Annahme: 0,4 % je Kauf/Verkauf
SCHLUPF = 0.001                             # Annahme: 0,1 % schlechterer Preis
# -----------------------------------------------------------
STAND, TRADES, BERICHT = "stand.json", "trades.csv", "BERICHT.md"


def hole_kurse(paar):
    url = f"https://api.kraken.com/0/public/OHLC?pair={paar}&interval=1440"
    for versuch in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "uebungs-bot"})
            with urllib.request.urlopen(req, timeout=30) as r:
                antwort = json.load(r)
            if antwort["error"]:
                raise RuntimeError(antwort["error"])
            zeilen = next(v for k, v in antwort["result"].items() if k != "last")
            # Die letzte Kerze ist der noch laufende Tag -> weglassen
            return [dict(t=int(z[0]), o=float(z[1]), h=float(z[2]), l=float(z[3]),
                         c=float(z[4])) for z in zeilen[:-1]]
        except Exception as fehler:
            letzter = fehler
            time.sleep(5 * (versuch + 1))
    raise SystemExit(f"Keine Kurse für {paar}: {letzter}")


def tag(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%d.%m.%Y")


# ---------- AGENT 1: ANALYST (schaut nur auf Kurse) ----------
def analyst(k):
    """k = Kerzen bis einschließlich heute"""
    schluss = [x["c"] for x in k]
    kurz, lang = sum(schluss[-KURZ:]) / KURZ, sum(schluss[-LANG:]) / LANG
    atr = sum(max(k[i]["h"], k[i-1]["c"]) - min(k[i]["l"], k[i-1]["c"])
              for i in range(len(k) - 14, len(k))) / 14
    if schluss[-1] > lang and kurz > lang:
        return "KAUFEN", atr, "Aufwärtstrend"
    if schluss[-1] < lang:
        return "VERKAUFEN", atr, "Kurs unter 50-Tage-Schnitt"
    return "WARTEN", atr, "kein klarer Trend"


# ---------- AGENT 2: RISIKO-CHEF (hat das letzte Wort) ----------
def risiko_chef(s, wert, preis, atr):
    if s["pausiert"]:
        return 0.0, "Notbremse aktiv"
    abstand = STOP_ATR * atr
    if abstand <= 0 or abstand >= preis:
        return 0.0, "Schwankung nicht berechenbar"
    betrag = min(wert * RISIKO_PRO_TRADE / abstand * preis, wert * MAX_ANTEIL,
                 s["geld"] / (1 + GEBUEHR))
    return (betrag, "ok") if betrag >= 10 else (0.0, "zu wenig Geld frei")


# ---------- AGENT 3: HÄNDLER (führt nur virtuell aus) ----------
def kaufe(s, coin, t, preis, betrag, atr):
    p = preis * (1 + SCHLUPF)
    s["geld"] -= betrag * (1 + GEBUEHR)
    s["pos"][coin] = dict(menge=betrag / p, einstieg=p, stop=p - STOP_ATR * atr,
                          kosten=betrag * (1 + GEBUEHR))
    return [tag(t), coin, "KAUF", round(p, 2), round(betrag, 2), "", "Aufwärtstrend"]


def verkaufe(s, coin, t, preis, grund):
    pos = s["pos"].pop(coin)
    p = preis * (1 - SCHLUPF)
    erloes = pos["menge"] * p * (1 - GEBUEHR)
    s["geld"] += erloes
    return [tag(t), coin, "VERKAUF", round(p, 2), round(erloes, 2),
            round(erloes - pos["kosten"], 2), grund]


def gesamtwert(s, preise):
    return s["geld"] + sum(p["menge"] * preise[c] for c, p in s["pos"].items())


def neuer_stand():
    return dict(geld=STARTGELD, pos={}, hoch=STARTGELD, pausiert=False,
                letzter_tag=0, start=None, verlauf=[])


def ein_tag(s, daten, t):
    """Ein abgeschlossener Tag. Derselbe Code läuft im Test und im Alltag."""
    trades, notizen = [], []
    kerzen = {c: [x for x in k if x["t"] <= t] for c, k in daten.items()}
    preise = {c: k[-1]["c"] for c, k in kerzen.items()}
    gestoppt = set()
    for c, k in kerzen.items():             # zuerst Stops prüfen
        if c in s["pos"] and k[-1]["l"] <= s["pos"][c]["stop"]:
            trades.append(verkaufe(s, c, t, min(k[-1]["o"], s["pos"][c]["stop"]), "Stop"))
            gestoppt.add(c)
    wert = gesamtwert(s, preise)
    s["hoch"] = max(s["hoch"], wert)
    if wert < s["hoch"] * (1 - NOTBREMSE):
        s["pausiert"] = True
    for c, k in kerzen.items():
        signal, atr, grund = analyst(k)
        ergebnis = "nichts zu tun"
        if c in gestoppt:
            ergebnis = "heute durch Stop verkauft"
        elif signal == "VERKAUFEN" and c in s["pos"]:
            trades.append(verkaufe(s, c, t, preise[c], grund))
            ergebnis = "verkauft"
        elif c in s["pos"]:
            ergebnis = "halten"
        elif signal == "KAUFEN":
            betrag, ok = risiko_chef(s, gesamtwert(s, preise), preise[c], atr)
            if betrag:
                trades.append(kaufe(s, c, t, preise[c], betrag, atr))
                ergebnis = f"gekauft für {betrag:.2f} €"
            else:
                ergebnis = f"Risiko-Chef sagt Nein: {ok}"
        notizen.append((c, preise[c], signal, grund, ergebnis))
    s["letzter_tag"] = t
    if s["start"] is None:
        s["start"] = dict(tag=t, preise=preise)
    s["verlauf"].append([t, round(gesamtwert(s, preise), 2)])
    return trades, notizen, preise


def halten_wert(start, preise):
    """Vergleich: am ersten Tag alles gleich verteilt gekauft und nie angefasst"""
    teil = STARTGELD / len(preise) * (1 - GEBUEHR) * (1 - SCHLUPF)
    return sum(teil * preise[c] / start["preise"][c] for c in preise)


def groesster_ruecksetzer(werte):
    hoch, tief = werte[0], 0.0
    for w in werte:
        hoch = max(hoch, w)
        tief = max(tief, 1 - w / hoch)
    return tief


def gemeinsame_tage(daten):
    return sorted(set.intersection(*[{x["t"] for x in k} for k in daten.values()]))


def rueckblick(daten):
    s, alle = neuer_stand(), []
    halten = []
    for t in gemeinsame_tage(daten)[LANG:]:
        tr, _, preise = ein_tag(s, daten, t)
        alle += tr
        halten.append(halten_wert(s["start"], preise))
    zu = [x[5] for x in alle if x[2] == "VERKAUF"]
    werte = [w for _, w in s["verlauf"]]
    return dict(von=tag(s["start"]["tag"]), bis=tag(s["letzter_tag"]), ende=werte[-1],
                halten=halten[-1], trades=len(zu), gewinner=sum(g > 0 for g in zu),
                dd=groesster_ruecksetzer(werte), dd_halten=groesster_ruecksetzer(halten),
                pausiert=s["pausiert"])


# ---------- AGENT 4: BUCHHALTER (schreibt den Bericht) ----------
def buchhalter(s, notizen, preise, rb):
    wert, halten = gesamtwert(s, preise), halten_wert(s["start"], preise)
    z = ["# Tagesbericht – virtuelles Geld", "",
         f"Stand: Tagesschluss {tag(s['letzter_tag'])}, gestartet {tag(s['start']['tag'])}", "",
         f"- **Bot:** {wert:.2f} € ({(wert/STARTGELD-1)*100:+.2f} %)",
         f"- **Einfach nur halten:** {halten:.2f} € ({(halten/STARTGELD-1)*100:+.2f} %)",
         f"- **Freies Geld:** {s['geld']:.2f} €",
         f"- **Notbremse:** {'AKTIV, keine neuen Käufe' if s['pausiert'] else 'aus'}", "",
         "## Was die Agenten entschieden haben", ""]
    for c, p, sig, grund, erg in notizen:
        z.append(f"- **{c}** ({p:.2f} €): Analyst sagt {sig} ({grund}). Ergebnis: {erg}")
    z += ["", "## Offene Positionen", ""]
    z += [f"- {c}: gekauft bei {p['einstieg']:.2f} €, Stop bei {p['stop']:.2f} €"
          for c, p in s["pos"].items()] or ["- keine"]
    z += ["", "## Rückblick-Test auf alten Kursen", "",
          f"{rb['von']} bis {rb['bis']}, Start {STARTGELD:.0f} €, mit Gebühren", "",
          "| | Bot | Nur halten |", "|---|---|---|",
          f"| Endwert | {rb['ende']:.2f} € | {rb['halten']:.2f} € |",
          f"| Größter Rückgang | {rb['dd']*100:.1f} % | {rb['dd_halten']*100:.1f} % |", "",
          f"Abgeschlossene Trades: {rb['trades']}, davon mit Gewinn: {rb['gewinner']}."
          + (" Die Notbremse wurde ausgelöst." if rb["pausiert"] else ""), "",
          "Alte Ergebnisse sagen nicht voraus, was als Nächstes passiert."]
    return "\n".join(z) + "\n"


def main():
    daten = {c: hole_kurse(p) for c, p in COINS.items()}
    if min(len(k) for k in daten.values()) <= LANG + 1:
        raise SystemExit("Zu wenige Kursdaten.")
    rb = rueckblick(daten)
    if "test" in sys.argv[1:]:
        print(json.dumps(rb, indent=2, ensure_ascii=False))
        return
    s = json.load(open(STAND)) if os.path.exists(STAND) else neuer_stand()
    tage = gemeinsame_tage(daten)
    # erster Lauf: nur gestern. Danach: jeder verpasste Tag wird nachgeholt.
    offen = [t for t in tage[LANG:] if t > s["letzter_tag"]] if s["letzter_tag"] else tage[-1:]
    if not offen:
        print("Schon erledigt, kein neuer abgeschlossener Tag.")
        return
    neue = []
    for t in offen:
        tr, notizen, preise = ein_tag(s, daten, t)
        neue += tr
    neu = not os.path.exists(TRADES)
    with open(TRADES, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if neu:
            w.writerow(["Datum", "Coin", "Aktion", "Preis", "Betrag", "Gewinn", "Grund"])
        w.writerows(neue)
    text = buchhalter(s, notizen, preise, rb)
    open(BERICHT, "w", encoding="utf-8").write(text)
    json.dump(s, open(STAND, "w"), indent=1)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(text)


if __name__ == "__main__":
    main()
