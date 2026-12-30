# WalleeGuard Gateway — pilotaż OpenAI

Serwer obsługuje POST /v1/responses i POST /v1/chat/completions. Domyślnie brama jest wyłączona. Dostęp uzyskuje jeden aktywny endpoint. Utwórz w dashboardzie osobny endpoint Szymus Chat. Nie używaj tokenu administratora ani profilu przeglądarki.

## Konfiguracja

1. W prywatnym pliku .env obok compose.yaml ustaw GATEWAY_ENDPOINT_ID na UUID nowego endpointu i GATEWAY_OPENAI_KEY na klucz projektu OpenAI. Zachowaj istniejący PROMPT_TOKEN. Zabezpiecz plik przed odczytem przez inne konta. GATEWAY_MODEL domyślnie ma wartość gpt-4.1-mini.
2. Uruchom docker compose up -d --build observatory. Zachowaj dotychczasowy wolumen danych i sprawdź reguły critical w dashboardzie. Włącz przynajmniej detekcję sekretów, e-mail i PESEL. Bez aktywnych reguł żądania przechodzą bez blokad treści.
3. Dla Workera wystaw przez HTTPS tylko dwie trasy POST bramy. Ogranicz ruch na brzegu i zachowaj prywatny dostęp do panelu. Token endpointu posiada także standardowe uprawnienia do API wtyczki. Trzymaj go po stronie serwera.
4. W Workerze ustaw WALLEEGUARD_ORIGIN na adres HTTPS bez ścieżki, a sekret WALLEEGUARD_TOKEN na token endpointu. Wspólna funkcja ask powinna używać poniższego wzorca dla obu etapów rozmowy z Wiki.

~~~js
const origin = new URL(env.WALLEEGUARD_ORIGIN)
if (origin.protocol !== 'https:' || !env.WALLEEGUARD_TOKEN) throw Error('Gateway configuration')
const response = await fetch(origin.origin + '/v1/responses', {
  method: 'POST', redirect: 'error',
  headers: {Authorization: 'Bearer ' + env.WALLEEGUARD_TOKEN, 'Content-Type': 'application/json'},
  body: JSON.stringify(payload), signal
})
~~~

5. Przetestuj zwykłą odpowiedź, wywołanie funkcji Wiki i powrót z wynikiem. Dodaj na chwilę regułę critical dla fikcyjnej frazy i potwierdź 403 policy_blocked oraz wpis w dashboardzie. Wyklucz automatyczne ponawianie przez SDK. Po przełączeniu usuń klucz OpenAI z Workera. Awaria bramy ma zatrzymać wysyłkę. Cofnięcie tokenu endpointu odcina dostęp. Usunięcie GATEWAY_ENDPOINT_ID i ponowne utworzenie kontenera wyłącza bramę.

## Zakres

JSON do 64 KiB, tekst i funkcje klienta, bez streamingu, plików i narzędzi hostowanych. Domyślnie 512 tokenów odpowiedzi, maksymalnie 1024. Do 30 decyzji na 60 sekund dla endpointu, razem z blokadami. Jedna wiadomość z Wiki może zużyć dwie decyzje. Limit nie gwarantuje pułapu wydatków.

Reguły dotyczą danych wejściowych, także historii, instrukcji i wyników funkcji. Dopasowanie critical blokuje całe żądanie. Pozostałe poziomy rejestrują dopasowanie i przepuszczają dane bez maskowania. Odpowiedź modelu wraca bez oceny. Serwer wymusza store=false. W zdarzeniach zapisuje decyzję, dopasowane reguły, trasę, status HTTP i łączną liczbę tokenów, gdy dostawca ją zwróci. Pole allowed oznacza zgodę reguł, a nie sukces u dostawcy. Nie wpisuj prawdziwych sekretów w definicje reguł.
