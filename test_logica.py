"""Test della logica pura di app.py:  python -m pytest test_logica.py   (oppure: python test_logica.py)"""
import json, os, sys, tempfile, time, types
from datetime import date, datetime, timedelta
from unittest import mock

try:
    import streamlit  # noqa: F401
except ImportError:  # ambiente senza streamlit: stub minimale
    stub = mock.MagicMock()
    stub.cache_resource = lambda f=None, **k: (f if f else (lambda g: g))
    stub.cache_data = lambda *a, **k: (a[0] if a and callable(a[0]) else (lambda g: g))
    sys.modules["streamlit"] = stub

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app


def test_valuta_esito():
    v = app.valuta_esito
    assert v("1 (Vittoria Casa)", 2, 1) is True and v("2 (Vittoria Ospite)", 2, 1) is False
    assert v("X", 1, 1) is True and v("1X", 0, 1) is False and v("X2", 0, 1) is True and v("12", 1, 1) is False
    assert v("Over 2.5", 2, 1) is True and v("Over 2.5", 1, 1) is False
    assert v("Under 2.5", 1, 1) is True and v("Under 3.5", 3, 1) is False
    assert v("Goal (Entrambe Segnano)", 1, 1) is True and v("Goal", 2, 0) is False and v("NoGoal", 2, 0) is True
    # bug originale: "1X + Under 3.5" ignorava Under 3.5
    assert v("1X + Under 3.5", 4, 0) is False
    assert v("1X + Under 3.5", 1, 1) is True
    assert v("1 + Over 1.5", 2, 0) is True and v("1 + Over 1.5", 1, 0) is False
    assert v("Boh", 1, 1) is None and v("", 1, 1) is None and v("1 + Boh", 1, 0) is None


def test_esito_ticket():
    assert app.esito_ticket([{"EsitoLeg": True}, {"EsitoLeg": False}, {"EsitoLeg": None}]) == "perso"
    assert app.esito_ticket([{"EsitoLeg": True}, {"EsitoLeg": True}]) == "vinto"
    assert app.esito_ticket([{"EsitoLeg": True}, {"EsitoLeg": None}]) is None
    assert app.esito_ticket([]) is None


def test_migrazione_json_reali():
    base = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(base, "archivio_scommesse.json"), encoding="utf-8") as f:
        vecchio = json.load(f)
    nuovo, scartati = app.normalizza_archivio(vecchio)
    assert scartati == 0 and len(nuovo) == len(vecchio)
    assert len({t["id_schedina"] for t in nuovo}) == len(nuovo)
    for o, n in zip(vecchio, nuovo):
        assert n["stato"] == (o.get("stato_manuale") if o.get("concluso") else "attesa")
        assert n["quota_totale"] == round(o["quota_totale"], 2)
        for p in n["partite"]:
            assert p["Esito"] and p["Quota"] >= 1.0 and (p["Casa"] and p["Ospite"] or " vs " not in p["Match"])
            assert "EV" not in p and "ValueBet" not in p
    # idempotente
    assert app.normalizza_archivio(nuovo)[0] == nuovo


def test_normalizza_robusto():
    arch, scartati = app.normalizza_archivio([None, 5, {"partite": "x"}, {"id_schedina": "a"}, {"id_schedina": "a"}])
    assert scartati == 2 and len({t["id_schedina"] for t in arch}) == 3
    assert app.normalizza_finanza(None) == {"bankroll_iniziale": 0.0, "movimenti": []}
    f = app.normalizza_finanza({"bankroll_iniziale": "35,8x", "movimenti": [{"importo": -5}, {"importo": 0}, 3]})
    assert f["bankroll_iniziale"] == 0.0 and f["movimenti"][0]["tipo"].startswith("Prelievo") and len(f["movimenti"]) == 1


def _ticket(stato, importo, quota, data="01/11/2026 10:00"):
    return app.normalizza_ticket({"id_schedina": data + stato, "data_salvataggio": data, "importo_giocato": importo,
                                  "quota_totale": quota, "stato": stato, "partite": []})


def test_bilancio():
    fin = {"bankroll_iniziale": 100.0, "movimenti": [{"importo": 20.0}, {"importo": -10.0}]}
    arch = [_ticket("vinto", 10, 2.0, "01/11/2026 10:00"), _ticket("perso", 10, 3.0, "02/11/2026 10:00"),
            _ticket("attesa", 5, 1.5, "03/11/2026 10:00")]
    b = app.calcola_bilancio(arch, fin)
    assert b["netto"] == 0.0 and b["in_gioco"] == 5.0 and b["ritorno"] == 20.0
    assert b["cassa"] == 105.0            # 110 base + 0 netto - 5 in gioco
    assert b["roi"] == 0.0 and b["win_rate"] == 50.0
    s = app.serie_cassa(arch, fin)
    assert list(s["Saldo cassa (€)"]) == [110.0, 120.0, 110.0]
    assert app.calcola_bilancio([], {"bankroll_iniziale": 0, "movimenti": []})["roi"] is None


def test_persistenza_atomica_e_fallback():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "x.json")
        assert app.leggi_json_con_fallback(p) == (None, None)       # nessun dato finto
        assert app.scrivi_json_atomico(p, [1]) is None
        assert app.scrivi_json_atomico(p, [1, 2]) is None            # crea .bak con [1]
        assert app.leggi_json_con_fallback(p) == ([1, 2], None)
        open(p, "w").write("{rotto")
        dati, avviso = app.leggi_json_con_fallback(p)
        assert dati == [1] and "bak" in avviso
        assert any(n.startswith("x.json.corrotto-") for n in os.listdir(d))
        assert not [n for n in os.listdir(d) if n.endswith(".tmp")]
        # lista vuota: resta vuota, non viene riempita con dati di esempio
        app.scrivi_json_atomico(p, [])
        assert app.leggi_json_con_fallback(p)[0] == []


ESPN = {"leagues": [{"name": "UEFA Nations League - League A"}], "events": [
    {"id": "100", "date": "2026-11-17T19:45Z",
     "status": {"type": {"state": "post", "completed": True}},
     "competitions": [{"competitors": [
         {"homeAway": "away", "score": "1", "team": {"shortDisplayName": "Norway", "name": "Norway"}},
         {"homeAway": "home", "score": "3", "team": {"shortDisplayName": "Denmark", "displayName": "Denmark"}}]}]},
    {"id": "101", "date": "2026-11-18T00:30Z", "status": {"type": {"state": "pre", "completed": False}},
     "competitions": [{"competitors": [
         {"homeAway": "home", "team": {"shortDisplayName": "Man City", "displayName": "Manchester City"}},
         {"homeAway": "away", "team": {"shortDisplayName": "Spurs", "displayName": "Tottenham Hotspur"}}]}]},
    {"id": "102", "date": "rotto", "competitions": []}]}


def test_semplifica_e_palinsesto():
    ev = app.semplifica_scoreboard(ESPN, "uefa.nations", "x")
    assert len(ev) == 2
    e = ev[0]
    assert (e["casa"], e["ospite"], e["gc"], e["go"]) == ("Denmark", "Norway", 3, 1)   # home/away non per posizione
    assert datetime.fromisoformat(e["inizio"]).strftime("%H:%M") == "20:45"             # fuso di Roma
    assert ev[1]["gc"] is None and ev[1]["stato"] == "pre"
    pal = app.costruisci_palinsesto({("a", "1"): ev, ("b", "1"): ev}, date(2026, 11, 17))
    assert [p["id"] for p in pal] == ["100"]                                           # dedup + filtro giorno
    assert [p["id"] for p in app.costruisci_palinsesto({("a", "1"): ev}, date(2026, 11, 18))] == ["101"]


def test_controlla_risultati_senza_rete():
    ev = app.semplifica_scoreboard(ESPN, "uefa.nations", "x")
    store = {"lock": __import__("threading").Lock(), "data": {}}
    for slug, _ in app.LEGHE:
        for g in ("20261116", "20261117", "20261118", "20261119"):
            store["data"][(slug, g)] = (time.time(), 3600, ev if slug == "uefa.nations" else [])
    def gamba(**kw):
        base = {"Data": "17/11/2026", "Ora": "20:45", "Competizione": "NL", "Casa": "Danimarca", "Ospite": "Norvegia",
                "Match": "Danimarca vs Norvegia", "Esito": "1", "Quota": 1.5}
        base.update(kw); return base
    t_ok = app.normalizza_ticket({"id_schedina": "a", "partite": [gamba(EventID="100", Lega="uefa.nations", Casa="Denmark", Ospite="Norway")],
                                  "quota_totale": 1.5, "importo_giocato": 10})
    t_perso = app.normalizza_ticket({"id_schedina": "b", "partite": [gamba(EventID="100", Lega="uefa.nations", Esito="2"), gamba(ID="z", Casa="Qui", Ospite="Qua", Match="Qui vs Qua")],
                                     "quota_totale": 2.0, "importo_giocato": 5})
    t_nomi = app.normalizza_ticket({"id_schedina": "c", "partite": [gamba(Casa="Man City", Ospite="Tottenham Hotspur", Data="18/11/2026")],
                                    "quota_totale": 1.5, "importo_giocato": 5})
    t_chiuso = app.normalizza_ticket({"id_schedina": "d", "stato": "vinto", "partite": [gamba()], "quota_totale": 1.5, "importo_giocato": 5})
    arch = [t_ok, t_perso, t_nomi, t_chiuso]
    r = app.controlla_risultati(arch, store, date(2026, 11, 19))
    assert r["errori"] == []
    assert t_ok["stato"] == "vinto" and t_ok["partite"][0]["Risultato"] == "3 - 1" and t_ok["chiusura"] == "auto"
    assert t_perso["stato"] == "perso"                     # persa subito, anche con un'altra gamba aperta
    assert t_nomi["stato"] == "attesa" and not t_nomi["partite"][0]["Finale"]   # partita non ancora giocata
    assert t_chiuso["partite"][0]["Risultato"] is None     # i ticket chiusi non si toccano
    # gambe future non generano richieste
    fut = app.normalizza_ticket({"id_schedina": "e", "partite": [gamba(Data="25/11/2026")], "quota_totale": 1.5, "importo_giocato": 1})
    assert app.controlla_risultati([fut], store, date(2026, 11, 19)) == {"gambe": 0, "chiusi": 0, "errori": []}


def test_parse_e_norm():
    assert app.norm_nome("Bosnia-Erzegovina") == "bosniaerzegovina" and app.norm_nome("Atlético") == "atletico"
    assert app.parse_iso("2026-11-17T19:45Z").strftime("%H:%M") == "20:45"
    assert app.parse_data("31/02/2026") is None
    assert app.chiave_ordine({"Data": "02/01/2027", "Ora": "10:00"}) > app.chiave_ordine({"Data": "31/12/2026", "Ora": "23:00"})


if __name__ == "__main__":
    for nome, f in list(globals().items()):
        if nome.startswith("test_"):
            f(); print("ok", nome)
