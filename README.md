# Wystawy w muzeach i galeriach w Polsce

Prosta strona z aktualnymi i nadchodzącymi wystawami w muzeach i galeriach w największych miastach: Warszawa, Kraków, Wrocław, Łódź, Poznań, Trójmiasto, Katowice i okolice (GZM) oraz Szczecin.

**Strona:** https://woland-it.github.io/wystawy-polska/

## Jak to działa

- `index.html` – jednostronicowa strona (zakładki miast, sekcje „Trwają teraz” i „Wkrótce”, przełącznik wystaw stałych, filtr bezpłatnych), czyta dane z `data/exhibitions.json`.
- `data/exhibitions.json` i `data/exhibitions.csv` – lista wystaw (tytuł, muzeum/galeria, miasto, data rozpoczęcia i zakończenia, rodzaj czasowa/stała, wstęp wolny jeśli znany, link, źródło).
- `scripts/update.py` – pobiera dane (tylko biblioteka standardowa Pythona). Gdy któreś źródło nie odpowie, zostają jego poprzednie, wciąż aktualne wystawy. Duplikaty między źródłami są scalane.
- `.github/workflows/update.yml` – GitHub Actions uruchamia skrypt co 3 dni (06:00 UTC, 07:00 czasu polskiego) i zapisuje zmiany. Można też uruchomić ręcznie: zakładka **Actions → Aktualizacja wystaw → Run workflow**.

Domyślnie strona pokazuje tylko wystawy czasowe. Wystawy, które kończą się w ciągu 14 dni, mają oznaczenie „kończy się wkrótce”.

## Źródła

- [bywa.my](https://bywa.my/) – wystawy w Warszawie (w tym galerie, domy kultury i muzea; informacja o wstępie wolnym, jeśli podana),
- [kultour.pl](https://kultour.pl/kalendarz/) – wybrany ogólnopolski kalendarz wystaw,
- strony muzeów i galerii: [Muzeum Narodowe w Warszawie](https://mnw.pl/pl/wystawy-czasowe/), [Muzeum Narodowe w Krakowie](https://mnk.pl/wszystkie-wystawy/), [Zachęta](https://zacheta.art.pl/pl/wystawy), [CSW Zamek Ujazdowski](https://u-jazdowski.pl/program/wystawy), [BWA Wrocław](https://bwa.wroc.pl/rodzaj-wydarzenia/wystawa/), [Muzeum Narodowe we Wrocławiu](https://mnwr.pl/category/wystawy-czasowe/), [BWA Katowice](https://bwa.katowice.pl/wystawy/), [ECS](https://ecs.gda.pl/aktywnosci/wystawy-czasowe/), [Zamek Książąt Pomorskich w Szczecinie](https://zamek.szczecin.pl/wydarzenia/wystawy/).

Daty i godziny otwarcia mogą się zmienić — przed wizytą warto sprawdzić stronę wystawy. „Katowice i okolice” obejmują miasta GZM (np. Chorzów, Bytom, Gliwice, Sosnowiec, Zabrze). Trójmiasto to Gdańsk, Gdynia i Sopot.

## Lokalnie

```
python3 scripts/update.py
python3 -m http.server   # i otwórz http://localhost:8000
```
