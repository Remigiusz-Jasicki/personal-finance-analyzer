"""Generuje syntetyczne pliki testowe. Układy są wymyślone i nie odwzorowują formatu żadnego banku."""
import json
from pathlib import Path

HERE = Path(__file__).parent
DATA = [  # data ISO, opis, kwota ze znakiem
    ("2026-09-01", "Wynagrodzenie wrzesień", 7850.00), ("2026-09-02", "Biedronka zakupy", -126.45),
    ("2026-09-03", "Orlen paliwo", -214.30), ("2026-09-05", "Czynsz najmu", -2370.00),
    ("2026-09-07", "Netflix subskrypcja", -49.00), ("2026-09-09", "Żabka, ul. Świętokrzyska", -18.99),
    ("2026-09-12", "Allegro zamówienie", -159.90), ("2026-09-15", "Lidl zakupy", -98.17),
    ("2026-09-18", "Zwrot za bilety", 64.00), ("2026-09-21", "Apteka „Pod Łabędziem”", -43.20),
    ("2026-09-25", "Spotify Premium", -23.99), ("2026-09-28", "Księgarnia źródło", -1056.70),
]


def pl(value, grouping=" "):
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", grouping)


def day(iso, pattern):
    y, m, d = iso.split("-")
    return pattern.format(y=y, m=m, d=d)


def write(name, lines, encoding="utf-8"):
    (HERE / name).write_bytes(("\r\n".join(lines) + "\r\n").encode(encoding))


write("01_przecinek_utf8.csv", ["date,description,amount",
      *(f'{d},"{t}",{a:.2f}' for d, t, a in DATA)])
write("02_srednik_windows1250.csv", ["Data operacji;Opis operacji;Kwota;Waluta",
      *(f"{day(d, '{d}.{m}.{y}')};{t};{pl(a)};PLN" for d, t, a in DATA)], "cp1250")
write("03_tabulator_osobne_kwoty.csv", ["Data\tTytuł\tWpływy\tWydatki",
      *(f"{day(d, '{d}-{m}-{y}')}\t{t}\t{pl(a) if a > 0 else ''}\t{pl(-a) if a < 0 else ''}" for d, t, a in DATA)])
write("04_wiersze_naglowkowe.csv", [
      "Zestawienie operacji;;;;", "Okres;01.09.2026;30.09.2026;;", "", "Data księgowania;Kontrahent;Tytuł;Kwota;Numer rachunku",
      *(f"{day(d, '{d}/{m}/{y}')};{t.split()[0]};{t};{pl(a, '.')};PL00111122223333444455556666" for d, t, a in DATA)],
      "cp1250")
write("05_kolumna_typu.csv", ["Dzień;Typ operacji;Wartość;Szczegóły",
      *(f"{d.replace('-', '/')};{'Uznanie' if a > 0 else 'Obciążenie'};{abs(a):.2f};{t}" for d, t, a in DATA)])
write("06_bledy_i_duplikaty.csv", ["Data;Opis;Kwota",
      "2026-10-01;Biedronka zakupy;-54,20", "2026-10-01;Biedronka zakupy;-54,20", "2026-02-30;Data nie istnieje;-10,00",
      "2026-10-03;Kwota tekstowa;abc", "2026-10-04;;-25,00", "2026-10-05;Brakuje kwoty", "2026-10-06;Zerowa kwota;0,00",
      "2026-10-07;Lidl zakupy;-87,15", "2026-10-08;Za dużo;-5,00;kolumn"])
write("07_brak_kolumny_kwoty.csv", ["Data;Opis", "2026-10-01;Biedronka zakupy", "2026-10-02;Lidl zakupy"])

# Dwa rachunki z tym samym przelewem: po imporcie obu aplikacja zaproponuje transfer.
write("08a_transfer_rachunek_A.csv", ["Data;Opis;Kwota", "2026-10-10;Przelew własny na oszczędności;-500,00",
                                      "2026-10-11;Orlen paliwo;-180,00"])
write("08b_transfer_rachunek_B.csv", ["Data;Opis;Kwota", "2026-10-11;Przelew własny z konta osobistego;500,00"])

write("09_niepoprawne_daty.csv", ["Data;Opis;Kwota", "01.11.2026;Biedronka zakupy;-32,10", "31.11.2026;Dzień nie istnieje;-10,00",
      "12.13.2026;Trzynasty miesiąc;-10,00", "wczoraj;Data słowna;-10,00", ";Brak daty;-10,00", "05.11.2026;Lidl zakupy;-61,75",
      "2026-11-06;Inny format daty;-10,00", "07.11.2026;Apteka;-18,40"])
write("10_nieprawidlowe_kwoty.csv", ["date,description,amount", '2026-11-01,"Biedronka zakupy",-45.10', "2026-11-02,Tekst,brak",
      '2026-11-03,Trzy miejsca po przecinku,-10.999', '2026-11-04,Zero,0.00', '2026-11-05,Pusta kwota,',
      '2026-11-06,Dwie kropki,-1.2.3', '2026-11-07,"Tysiące poprawne","-1,250.00"', "2026-11-08,Orlen paliwo,-199.99"])
write("11_duplikaty.csv", ["Data;Opis;Kwota", "2026-11-10;Kino bilety;-64,00", "2026-11-10;Kino bilety;-64,00",
      "2026-11-11;Spotify Premium;-23,99", "2026-11-10;KINO  bilety;-64,00", "2026-11-12;Kino bilety;-64,00"])

# Oczekiwany wynik każdego rekordu, zapisany ręcznie i niezależnie od kodu importu:
# numer wiersza → "ok|data|kwota|typ", "blad" albo "duplikat". "odrzucony" dotyczy całego pliku.
def ok(iso, amount):
    return f"ok|{iso}|{abs(amount):.2f}|{'income' if amount > 0 else 'expense'}"


def layout(first_line):
    return {str(first_line + i): ok(d, a) for i, (d, _, a) in enumerate(DATA)}


EXPECTED = {
    "01_przecinek_utf8.csv": layout(2), "02_srednik_windows1250.csv": layout(2),
    "03_tabulator_osobne_kwoty.csv": layout(2), "04_wiersze_naglowkowe.csv": layout(5), "05_kolumna_typu.csv": layout(2),
    "06_bledy_i_duplikaty.csv": {"2": ok("2026-10-01", -54.2), "3": "duplikat", "4": "blad", "5": "blad", "6": "blad",
                                 "7": "blad", "8": "blad", "9": ok("2026-10-07", -87.15), "10": "blad"},
    "07_brak_kolumny_kwoty.csv": "odrzucony",
    "08a_transfer_rachunek_A.csv": {"2": ok("2026-10-10", -500), "3": ok("2026-10-11", -180)},
    "08b_transfer_rachunek_B.csv": {"2": ok("2026-10-11", 500)},
    "09_niepoprawne_daty.csv": {"2": ok("2026-11-01", -32.1), "3": "blad", "4": "blad", "5": "blad", "6": "blad",
                                "7": ok("2026-11-05", -61.75), "8": "blad", "9": ok("2026-11-07", -18.4)},
    "10_nieprawidlowe_kwoty.csv": {"2": ok("2026-11-01", -45.1), "3": "blad", "4": "blad", "5": "blad", "6": "blad",
                                   "7": "blad", "8": ok("2026-11-07", -1250), "9": ok("2026-11-08", -199.99)},
    "11_duplikaty.csv": {"2": ok("2026-11-10", -64), "3": "duplikat", "4": ok("2026-11-11", -23.99), "5": "duplikat",
                         "6": ok("2026-11-12", -64)},
}
(HERE / "expected.json").write_text(json.dumps(EXPECTED, ensure_ascii=False, indent=1), encoding="utf-8")
