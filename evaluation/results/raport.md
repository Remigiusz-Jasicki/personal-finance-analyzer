# Wyniki pomiarów

Wykonano: 28.12.2026 12:19. Środowisko: system Linux x86_64, procesory 12, python 3.13.18, django 5.2.20, postgresql 16.16.

Dane syntetyczne: 5 użytkowników, 9987 transakcji, 48 miesięcy, 12 kategorii, 150 oznaczonych anomalii, 80 rekordów w parach duplikatów.

## Import CSV

Skuteczność: **100,0%** (94 z 94 rekordów potraktowanych zgodnie z `sample_data/expected.json`). Błędny rekord liczy się jako poprawnie przetworzony, gdy został odrzucony.

| Plik | Rekordy | Zgodne | Skuteczność |
|---|---|---|---|
| 01_przecinek_utf8.csv | 12 | 12 | 100,0% |
| 02_srednik_windows1250.csv | 12 | 12 | 100,0% |
| 03_tabulator_osobne_kwoty.csv | 12 | 12 | 100,0% |
| 04_wiersze_naglowkowe.csv | 12 | 12 | 100,0% |
| 05_kolumna_typu.csv | 12 | 12 | 100,0% |
| 06_bledy_i_duplikaty.csv | 9 | 9 | 100,0% |
| 07_brak_kolumny_kwoty.csv | 1 | 1 | 100,0% |
| 08a_transfer_rachunek_A.csv | 2 | 2 | 100,0% |
| 08b_transfer_rachunek_B.csv | 1 | 1 | 100,0% |
| 09_niepoprawne_daty.csv | 8 | 8 | 100,0% |
| 10_nieprawidlowe_kwoty.csv | 8 | 8 | 100,0% |
| 11_duplikaty.csv | 5 | 5 | 100,0% |

## Analiza finansowa

Porównanie z wartościami policzonymi niezależnie, bez kodu aplikacji, w trzech okresach dla każdego użytkownika.

| Obszar | Porównania | Zgodne |
|---|---|---|
| Suma przychodów | 15 | 15 |
| Suma wydatków | 15 | 15 |
| Saldo | 15 | 15 |
| Agregacje miesięczne | 315 | 315 |
| Agregacje według kategorii | 135 | 135 |
| Udziały procentowe | 135 | 135 |
| Wykluczenie transferów | 15 | 15 |

## Prognozowanie

Średnia z 5 użytkowników, rolling-origin, 19 wspólnych punktów odcięcia dla wszystkich metod i horyzontów.

| Horyzont | Metoda | MAE (zł) | RMSE (zł) | MASE | Najlepsza u |
|---|---|---|---|---|---|
| 1 mies. | Naiwna | 984,74 | 1 330,17 | 1,001 | 2 z 5 |
| 1 mies. | Sezonowa naiwna | 972,83 | 1 321,53 | 0,993 | 1 z 5 |
| 1 mies. | Holt-Winters | 966,64 | 1 241,09 | 0,975 | 2 z 5 |
| 3 mies. | Naiwna | 1 102,69 | 1 503,91 | 1,125 | 1 z 5 |
| 3 mies. | Sezonowa naiwna | 991,52 | 1 364,36 | 1,021 | 2 z 5 |
| 3 mies. | Holt-Winters | 990,17 | 1 298,19 | 1,015 | 2 z 5 |
| 6 mies. | Naiwna | 1 218,40 | 1 653,66 | 1,239 | 1 z 5 |
| 6 mies. | Sezonowa naiwna | 981,27 | 1 368,15 | 1,009 | 3 z 5 |
| 6 mies. | Holt-Winters | 1 025,67 | 1 337,66 | 1,051 | 1 z 5 |

## Wykrywanie anomalii

Ustawienia domyślne aplikacji. Etykiety użyto dopiero po zakończeniu wykrywania.

| Metoda | Wskazane | TP | FP | FN | Precision | Recall |
|---|---|---|---|---|---|---|
| IQR | 415 | 106 | 309 | 44 | 0,255 | 0,707 |
| Isolation Forest | 188 | 51 | 137 | 99 | 0,271 | 0,340 |

Wykryte według rodzaju anomalii:

| Rodzaj | IQR | Isolation Forest |
|---|---|---|
| kwota | 68 z 70 | 23 z 70 |
| kwota_subtelna | 12 z 30 | 0 z 30 |
| nietypowy_termin | 1 z 25 | 3 z 25 |
| nowy_odbiorca | 25 z 25 | 25 z 25 |

## Wydajność

Pełne żądania HTTP obsłużone przez aplikację, bez czasu sieci i rysowania w przeglądarce.

| Import 5000 rekordów | Wczytanie i rozpoznanie | Walidacja i podgląd | Zapis do bazy | Razem |
|---|---|---|---|---|
| próba 1, zapisano 5000 | 0,11 s | 0,40 s | 1,18 s | **1,69 s** |
| próba 2, zapisano 5000 | 0,09 s | 0,59 s | 1,51 s | **2,18 s** |

Wymaganie poniżej 5 s: spełnione.

| Pulpit, 10000 transakcji | Pierwsze | Mediana | Najdłuższe |
|---|---|---|---|
| Bieżący miesiąc | 0,06 s | 0,05 s | 0,06 s |
| Ostatnie 12 miesięcy | 0,09 s | 0,09 s | 0,10 s |
| Całe 48 miesięcy | 0,18 s | 0,18 s | 0,32 s |

Wymaganie poniżej 2 s (próby na okres: 7): spełnione.
