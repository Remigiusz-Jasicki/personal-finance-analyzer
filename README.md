# Personal Finance Analyzer

Aplikacja webowa do analizy wydatków, kontroli budżetu i prognozowania wydatków.
Django 5.2, PostgreSQL, pandas, NumPy, statsmodels, scikit-learn i Chart.js.

## Uruchomienie z Dockerem

```bash
docker compose up --build
docker compose exec web python manage.py seed_demo   # opcjonalne dane demonstracyjne
```

Aplikacja działa pod adresem http://localhost:8000.

## Uruchomienie bez Dockera

Potrzebujesz Pythona 3.11 lub nowszego i PostgreSQL 14 lub nowszego.

1. Utwórz bazę (w `psql` jako administrator). Uprawnienie `CREATEDB` jest potrzebne tylko do testów.

   ```sql
   CREATE ROLE finance LOGIN PASSWORD 'finance' CREATEDB;
   CREATE DATABASE finance OWNER finance;
   ```

2. Zainstaluj zależności i uruchom serwer.

   ```bash
   python -m venv .venv
   source .venv/bin/activate          # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   cp .env.example .env               # Windows: copy .env.example .env
   python manage.py migrate
   python manage.py seed_demo         # opcjonalnie
   python manage.py runserver
   ```

Konto demonstracyjne: login `demo`, hasło `Demo-Finanse-2026`. Zawiera 42 miesiące syntetycznych
transakcji. `python manage.py seed_demo --reset` usuwa je i tworzy od nowa.

## Testy i pomiary

```bash
python manage.py test                 # testy automatyczne
python manage.py evaluate_app         # pomiary jakości i wydajności
python manage.py generate_test_data   # 5 kont testowych, ok. 10 000 transakcji
```

Przy Dockerze poprzedź każde polecenie `docker compose exec web`.

- `evaluate_app` tworzy tymczasowe konta `ocena_*`, wykonuje pomiary, usuwa konta i zapisuje raport w
  `evaluation/results/raport.md`. Omówienie
  wyników jest w `evaluation/omowienie.md`.
- `generate_test_data` tworzy konta `tester1`–`tester5` (hasło `Tester-Finanse-2026`) i zapisuje prawdziwe etykiety
  anomalii oraz duplikatów w `evaluation/reference/`. Etykiety nie trafiają do bazy, więc algorytmy ich nie widzą.

## Struktura

| Miejsce | Zawartość |
|---|---|
| `finance/models.py` | encje, ograniczenia i indeksy |
| `finance/migrations/0002_ownership_trigger.py` | wyzwalacze pilnujące właściciela kategorii |
| `finance/services/` | logika: import, kategoryzacja, transfery, analizy, prognozy, anomalie |
| `finance/views/`, `finance/forms.py` | widoki HTML, API wykresów (`/api/...`) i walidacja |
| `finance/templates/`, `finance/static/` | interfejs |
| `finance/tests/` | testy automatyczne |
| `finance/testdata/` | generator danych syntetycznych i kod pomiarów |
| `evaluation/` | etykiety referencyjne, raport i omówienie |
| `sample_data/` | syntetyczne pliki CSV; układy nie odwzorowują formatu żadnego banku |

## Przykładowe pliki CSV

| Plik | Co sprawdza |
|---|---|
| `01`–`05` | te same transakcje w pięciu układach: separatory, kodowania, formaty dat, dwie kolumny kwot, kolumna typu |
| `06_bledy_i_duplikaty.csv` | błędne rekordy i powtórzenie |
| `07_brak_kolumny_kwoty.csv` | brak wymaganej kolumny |
| `09`, `10`, `11` | niepoprawne daty, nieprawidłowe kwoty, potencjalne duplikaty |
| `08a`, `08b` | dwie strony jednego przelewu; zaimportuj na dwa rachunki i otwórz Transakcje > Transfery |

## Przyjęte zasady

**Kwoty i typy.** Kwota jest zawsze dodatnia. Znaczenie określa `transaction_type`, a transfer ma dodatkowo
`transfer_direction` (`in` lub `out`), bo inaczej nie byłoby wiadomo, która strona jest wychodząca.

**Dodatkowe pola i encje.** Poza specyfikacją są: `UserSettings` (waluta podstawowa), `ImportSession` (plik
czekający na zatwierdzenie; po imporcie jego treść jest kasowana), `DismissedTransfer` (odrzucone propozycje),
`ForecastRun` (konfiguracja i porównanie wspólne dla wyników prognozy) oraz numer i saldo początkowe rachunku.

**Waluty.** Kwot w różnych walutach nie sumujemy. Widoki zbiorcze obejmują rachunki w walucie podstawowej,
a pozostałe można analizować po wybraniu rachunku.

**Duplikaty.** Fingerprint to SHA-256 z daty, kwoty, kierunku, znormalizowanego opisu, rachunku i numeru rachunku
z pliku. Ostrzegamy też przed tym samym rekordem na innym rachunku i przed podobnym opisem przy tej samej dacie
i kwocie. Fingerprint nie jest unikalny w bazie, bo dwie identyczne transakcje mogą być prawdziwe.

**Reguły kategorii.** Wygrywa wyższy priorytet, potem dłuższe słowo. Słowo musi zaczynać wyraz w opisie; wielkość
liter i polskie znaki nie mają znaczenia. Ręcznie wybranej kategorii reguły nie zmieniają.

**Okresy i średnie.** „Ostatnie N miesięcy” obejmuje bieżący miesiąc. Średnie liczymy tylko z pełnych miesięcy.

**Prognozy.** Dane wejściowe to miesięczne sumy wydatków do ostatniego zakończonego miesiąca, bez transferów.
Holt-Winters ma addytywny trend i sezonowość o długości 12, wymaga 24 miesięcy, a jego stany początkowe pochodzą
z heurystyki statsmodels. Ujemne prognozy zamieniamy na 0.

**Ocena prognoz.** Rolling-origin z rosnącym oknem, startem od 24 miesięcy i najwyżej 24 ostatnimi punktami
odcięcia. Wszystkie metody mają te same punkty i horyzont, a błędy obejmują każdy miesiąc horyzontu. Pełne porównanie
wymaga więc 24 miesięcy plus horyzont; od 13 miesięcy plus horyzont porównujemy tylko dwie metody naiwne.

**Anomalie.** IQR działa osobno w każdej kategorii (co najmniej 8 transakcji). Isolation Forest ma osobne modele dla
przychodów i wydatków (co najmniej 50 transakcji). Kategorię kodujemy częstością zamiast one-hot, bo na danych
demonstracyjnych model lepiej wskazywał wtedy nietypowe kwoty, a rzadziej całe rzadkie kategorie. Isolation Forest
zawsze oznacza ustalony odsetek transakcji, więc może wskazać też zwykły, ale duży wydatek, na przykład czynsz.

**Eksport CSV.** Lista transakcji eksportuje wszystkie rekordy spełniające bieżące filtry, a analiza zestawienie
miesięcy i kategorii. Opisy zaczynające się od `=`, `+`, `-` lub `@` dostają apostrof, żeby arkusz nie uruchomił formuły.

## Bezpieczeństwo i obsługa błędów

| Zagrożenie | Zabezpieczenie |
|---|---|
| Wyciek haseł | hash PBKDF2-SHA256 z solą, reguły siły hasła |
| CSRF | token w każdym formularzu i zapytaniu zmieniającym dane; brak tokenu daje stronę „Formularz wygasł” |
| XSS | automatyczne kodowanie znaków w szablonach oraz nagłówek Content-Security-Policy |
| Cudze dane | każdy widok wymaga logowania i szuka obiektów tylko wśród danych użytkownika; dodatkowo wyzwalacze w bazie |
| Złośliwy lub zbyt duży plik | kontrola rozszerzenia, rozmiaru (5 MB), kodowania, struktury i liczby rekordów (10 000) |
| CSV Injection | apostrof przed opisami zaczynającymi się od znaków formuły |
| Usunięcie konta | wymaga hasła i usuwa wszystkie powiązane dane w jednej transakcji bazy |

Przy `DEBUG=false` (tak działa Docker) użytkownik widzi strony błędów po polsku, a szczegóły trafiają tylko do logu
serwera. Klucz aplikacji w Dockerze powstaje przy pierwszym uruchomieniu i zostaje w prywatnym wolumenie.

## Podział projektu

Projekt ma jedną aplikację Django `finance`, podzieloną na moduły według dziedzin: konta, transakcje i transfery,
import, kategorie, analizy, budżety, prognozy i anomalie. Każda dziedzina ma osobny plik widoków w `finance/views/`,
a logika biznesowa jest poza widokami, w `finance/services/`. Modele są wspólne, bo encje są ze sobą ściśle powiązane
kluczami obcymi i ograniczeniami.

## Przed publicznym wdrożeniem

Ustaw `DEBUG=false`, `ALLOW_TEST_DATA=false`, losowy `SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, nowe hasło bazy oraz
`SECURE_COOKIES=true` za HTTPS. Aplikacja nie ma jeszcze odzyskiwania hasła e-mailem ani limitu prób logowania.
