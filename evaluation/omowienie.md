# Omówienie wyników

Liczby pochodzą z `results/raport.md`. Dane są syntetyczne, więc wyniki opisują zachowanie metod na tym zbiorze
i nie gwarantują takiej samej skuteczności na prawdziwych historiach bankowych.

## Anomalie

| Metoda | Precision | Recall |
|---|---|---|
| IQR | 0,255 | 0,707 |
| Isolation Forest | 0,271 | 0,340 |

**IQR** wykrywa ponad dwa razy więcej prawdziwych anomalii. Porównuje kwotę z typową w tej samej kategorii, a większość
wprowadzonych anomalii to właśnie zawyżone kwoty: znalazł 68 z 70 wyraźnych i 12 z 30 subtelnych. Nie analizuje dat,
dlatego prawie nie widzi zwykłych opłat w nietypowym dniu (1 z 25).

**Isolation Forest** ocenia kilka cech naraz i oznacza ustalony odsetek transakcji (2%), więc ma mniej wskazań. Wykrył
wszystkie transakcje z jednorazowym odbiorcą, ale tylko 23 z 70 wyraźnie zawyżonych kwot. Mimo cech kalendarzowych
znalazł zaledwie 3 z 25 nietypowych terminów, bo sam dzień miesiąca zmienia ocenę zbyt słabo.

**Niska precyzja obu metod** oznacza, że mniej więcej 3 z 4 wskazań to fałszywe alarmy. Zbiór celowo zawiera zwykłe,
ale rzadkie duże wydatki: noclegi wakacyjne, meble, leczenie, zimowe ogrzewanie. Dla algorytmu wyglądają jak anomalie,
choć etykiety ich tak nie oznaczają. Dlatego aplikacja prosi użytkownika o weryfikację i niczego nie zmienia sama.

**Niezależność oceny.** Ustawienia (1,5 × IQR, odsetek 2%, zestaw cech) powstały przed tym zbiorem i nie były zmieniane
po poznaniu wyników. Kodowanie kategorii dobrano wcześniej na innym zbiorze, z polecenia `seed_demo`.

## Prognozy

Dla horyzontu 1 i 3 miesięcy najniższe średnie MASE ma Holt-Winters (0,975 i 1,015), a dla 6 miesięcy metoda sezonowa
naiwna (1,009 wobec 1,051). Różnice między tymi dwiema metodami są małe, a zwycięzca zależy od użytkownika, więc nie
można uznać żadnej za zawsze najlepszą. Metoda naiwna traci najwięcej wraz z wydłużaniem horyzontu. MASE bliskie 1
oznacza błąd zbliżony do sezonowego błędu naiwnego w danych treningowych: nieregularne, duże wydatki trudno przewidzieć.

## Wydajność

Import 5000 rekordów trwał najwyżej 2,18 s (wymaganie: 5 s), a pulpit użytkownika z 10 000 transakcji najwyżej 0,32 s
(wymaganie: 2 s). Pomiar obejmuje całe żądanie po stronie serwera, bez sieci i rysowania strony w przeglądarce.
Czasy zależą od komputera, dlatego pomiar trzeba powtórzyć w środowisku, które opisujesz.
