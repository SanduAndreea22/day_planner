# Zori: planul de lucru

Aplicația se numește **Zori**, un planner de viață în română, pentru femei. Se construiește peste aplicația existentă (`day_planner`, fostul „Emotional Planner"), nu separat. Heyglowly.com e doar inspirație pentru structură: textele, imaginile, exemplele și aspectul nu se copiază.

Fișier scris pentru Andreea și pentru orice sesiune viitoare. Citește-l la început, înainte să faci orice.

## Reguli de lucru (stabilite de Andreea)

1. **Un pas pe rând, apoi te oprești.** După fiecare pagină: arată ce s-a făcut, spune ce nu e făcut, întreabă înainte de următoarea. Nu înlănțui pagini.
2. **Dacă nu știi ce trebuie să cuprindă un modul, o întrebi pe Andreea** înainte de cod (cerință directă de la ea). Nu ghici și nu copia heyglowly: pune întrebări scurte, cu variante, apoi construiește.
3. **Totul în română**, natural și cald. Răspunsurile către ea tot în română. Feedback sincer, argumentat, nu doar aprobare.
4. **Brandul Zori**: crem `#FBF4EC`, roz pudră `#E8A5A0`, terracotta `#C8654A`, salvie `#A9B8A0`, maro închis `#3B2A26`. Titluri Fraunces cu cuvântul-cheie în italic, text Inter. Soarele care răsare din marginea de jos a cardurilor e elementul semnătură. Fără alte culori, fără poze stock, emoji rar. Ton încurajator („un streak pierdut nu e un eșec").
5. **Fiecare pagină are teste** (inclusiv: datele unui utilizator nu apar la altul, text escapat, limite). Suita trebuie să treacă înainte de commit. `makemigrations --check` curat.
6. **Git**: lucrează pe `claude/nice-einstein-bjx893`. Pe `main` se pune **doar când Andreea cere explicit**, fiindcă Render face deploy automat de acolo. Fast-forward, fără force-push. Fără PR dacă nu cere.
7. **Nimic inventat**: prețuri, zile de retur, texte legale rămân `[de completat]` până decide ea.
8. **Auditul final** cu skill-ul `audit-cod-django` e obligatoriu înainte să spui „gata". Nu e făcut încă.

## Ordinea paginilor (cea din captura heyglowly, aleasă de Andreea)

Legendă: ✅ gata · 🟡 parțial · ⬜ de făcut

| # | Pagină | Stare | Note |
|---|--------|-------|------|
| 1 | **Azi** | ✅ | obiceiuri de azi, program, brain dump, starea „zi completă" |
| 2 | **Săptămâna** (Week plan) | ✅ | luni–duminică, 3 priorități pe săptămână, program pe ore pe orice zi (refolosește `TimeBlock`/`Day`), obiceiuri făcute pe zi, „de făcut" din brain dump mutate pe o zi (apar și în Azi). Andreea a lăsat alegerea formatului la noi. Pagina veche `weekly_score` e orfană (engleză), de curățat |
| 3 | **Obiceiuri și corp** | ✅ | obiceiuri (țintă pe zi, rețea lunară, streak blând) + „Corpul tău": somn (ore, cum te simți) și energie 1–5, grafic pe 14 zile, medie pe 7. Apa e un obicei cu țintă 8. **Greutatea/măsurătorile NU sunt făcute intenționat**: le lăsăm în grupul „date de sănătate" (ca ciclul), cu consimțământ explicit și fără ținte, fără verde/roșu. Somnul poate conta și el ca dată de sănătate: de verificat cu cine face textele legale |
| 4 | **Rutine** | ✅ | mai multe rutine (max 6, ex. Dimineața/Seara), pași în ordine (max 15, mutabili sus/jos), minute opționale pe pas cu total, bifare zilnică, apar și în Azi. Fără streak (alegere deliberată: să nu adauge presiune). „Zi completă" din Azi se bazează doar pe obiceiuri, nu și pe rutine |
| 5 | **Proiecte** | ✅ | pagină de listă (filtre pe stare, carduri cu copertă colorată din paletă + litera proiectului), pagină separată „Proiect nou", pagina fiecărui proiect (pași bifabili cu progres calculat automat, notițe), editare, +/−10% când nu are pași. **Fără poze** (brand fără stock; pe Render discul e efemer, pozele proprii cer stocare externă: de decis dacă le vrea). Pașii din proiect nu se pot încă pune pe o zi din Săptămâna |
| 6 | **Note** | ✅ | titlu opțional + text, fixare sus (grup „Fixate"), pagină separată „Notă nouă" și de editare, ștergere. **Căutarea a fost refăcută**: una singură în română peste note, jurnal, proiecte, brain dump și zilele vechi (rezultate grupate, evidențiate, max 15/grup). Filtrul vechi după stări (5 stări) a dispărut. Fără etichete/foldere deocamdată (de adăugat dacă o cere) |
| 7 | **Jurnal** | ✅ | întrebarea zilei, 4 stări, zilele trecute. Lipsește salvarea automată |
| 8 | **Anul tău** | ✅ | selector de an (cu 5 ani înapoi și 3 înainte de anul curent, deci merge și în 2028 fără modificări), cuvântul anului + ce vrea să simtă, o temă pe lună (luna curentă marcată „acum"), până la 12 obiective bifabile, recapitularea („ce a mers bine" / „ce las în urmă") doar pentru anul curent și cele trecute. Obiectivele de aici sunt scurte; pagina 9 „Obiective" va fi cea detaliată |
| 9 | **Obiective** | ✅ | listă cu filtre (Toate / În lucru / Atinse), pagină separată „Obiectiv nou", pagina fiecărui obiectiv: „de ce contează", categorie, termen (trecut = formulat blând), pași bifabili (max 20) cu progres calculat singur; fără pași se marchează „atins" de mână. Intră în căutare, export, ștergerea contului. Nu e legat de „Anul tău" (acolo sunt obiective scurte) |
| 10 | **Bucket list** | ✅ | dorințe cu 5 categorii (Călătorii, Experiențe, De învățat, Creative, Altele), filtre pe stare + categorie, bifare rapidă din listă (data = azi) sau din pagina dorinței cu dată + amintire scurtă (max 600 caractere, data nu poate fi în viitor). Redeschiderea păstrează amintirea. Max 200 de dorințe. Intră în căutare, export, ștergerea contului. Fără poze |
| 11 | **Provocări** | ✅ | provocări de 7/10/14/21/30/60/100 de zile, cu 6 idei gata făcute (texte proprii) care completează formularul + provocări proprii; grilă de zile bifabile (și zile trecute), o zi ratată nu o oprește, mesaje blânde la final. Grupate: în desfășurare / urmează / încheiate. Durata și data de început nu se pot schimba după creare (ca să nu se piardă bifele). Max 30. Intră în căutare, export, ștergerea contului. **Nu e legată de Obiceiuri sau de Azi încă** |
| 12 | **Antrenamente** | ✅ | jurnal simplu: data, tip (8 tipuri), minute (1–600), cum te-ai simțit (opțional, 3 trepte), notă scurtă. Rezumat pe săptămâna curentă și pe lună (antrenamente, minute, zile active, tipuri), navigare pe luni (5 ani înapoi). Max 10 pe zi. **Fără exerciții/serii/greutăți și fără cântar/măsurători** (de adăugat doar dacă o cere). Intră în căutare, export, ștergerea contului. Neintegrat cu Săptămâna/Azi |
| 13 | **Mese și rețete** | ✅ | rețete proprii (nume, tip, timp, porții, ingrediente unul pe rând, pași; max 200) cu listă filtrabilă și pagină separată pentru fiecare + plan pe săptămână (7 zile × mic dejun/prânz/cină: o rețetă din listă sau text liber, salvat pe zi), navigare pe săptămâni. Ștergerea unei rețete păstrează numele în zilele planificate. **Fără calorii/macronutrienți.** Intră în căutare, export, ștergerea contului. **Lista de cumpărături NU e legată încă** (se leagă la pagina 20) |
| 14 | ~~Glow & Ciclu~~ | ❌ anulat | Anulat de Andreea. „Glow" nu a fost niciodată o funcționalitate (era doar numele paginii din referință) și skincare/rutine/obiceiuri există deja în Obiceiuri, Rutine și Azi. Ciclul (date de sănătate) nu se construiește. Nu există cod pentru el. |
| 15 | **Bani** | ✅ | venit estimat pe lună, plafoane lunare pe 8 categorii (rămân de la o lună la alta), cheltuieli notate de mână (sumă, categorie, dată, notă), cât ai cheltuit și cât a rămas, bară pe categorie, ton blând („Peste plan cu X lei. Se întâmplă, luna viitoare o iei de la capăt"). Sume în lei, scriere românească („1.234,50", „1.000" = o mie). **Fără conturi bancare, fără conectare la bancă.** Nu apare în căutare, Azi sau Săptămâna; intră în export (2 csv) și în ștergerea contului; nu e în panoul de administrare. Max 5000 de cheltuieli. ⚠ **Înainte de utilizatori reali: politica de confidențialitate în română trebuie să menționeze aceste date** (`[de completat]`) |
| 16 | **Bibliotecă** | ✅ | cărți cu autor, stare (De citit / O citesc acum / Citită), evaluare 1–5 stele (opțională), dată de terminare (implicit azi când e citită, ștearsă dacă nu mai e citită), „ce am reținut" (max 600). Filtre pe stare cu numărătoare, „N cărți citite în <an>". Max 500. Fără copertă. **Doar cărți** (filme/podcasturi/citate nu sunt incluse). Intră în căutare, export, ștergerea contului |
| 17 | **Învățare** | ✅ | pagină în meniu, cu teste (`test_learning.py`) |
| 18 | **Călătorii** | ✅ | destinație, stare (Visez la ea / O planific / E rezervată / Am fost), date opționale (întoarcerea nu poate fi înaintea plecării, verificat și în baza de date), note (max 1000), „Peste N zile"/„Pleci azi"/„Pleci mâine", listă de bagaje bifabilă (max 60) cu buton „listă de bază" (8 lucruri, texte proprii). Ordonate: rezervate, planificate, visate, apoi cele făcute (recente întâi). Max 100. **Fără buget, itinerar structurat, numere de rezervare/documente** (formularul avertizează). Intră în căutare, export, ștergerea contului |
| 19 | **Casă** | ✅ | treburi care revin (nume, cameră, cât de des: zilnic … la 6 luni): secțiunile „De făcut" și „Urmează", ton blând („te așteaptă de 3 zile", niciodată „întârziat"); bifatul mută data următoare, a doua apăsare în aceeași zi anulează. Listă separată „de reparat sau de cumpărat pentru casă" (fără sume, fără facturi). Max 100 + 100. Intră în căutare, export, ștergerea contului |
| 20 | **Cumpărături** | ✅ | listă bifabilă pe secțiuni în ordinea magazinului (legume, lactate, carne, pâine, cămară, curățenie, altele), cumpăratele coboară separat, „Scoate ce am cumpărat"; nu adaugă dubluri. Buton „Adaugă pe lista de cumpărături" pe fiecare rețetă (ingredientele ei). Max 200. **Fără prețuri sau sume.** Intră în căutare, export, ștergerea contului |
| 21 | **Oamenii mei** | ✅ | persoană cu prenume, relație (familie/prieteni/colegi/alții), zi de naștere (ziua și luna, anul opțional; 29 februarie ține cont de anii fără), ritm dorit de contact + ultima discuție, idei de cadouri, notă scurtă (500). Pe pagină: „Zile de naștere în curând" (30 de zile), „Ți-ar prinde bine să scrii" cu buton „Am vorbit" (ton blând), filtre pe relație. **Fără telefon/adresă/email** (formularul avertizează). Max 200. Căutare, export, ștergerea contului |

Notă: **Brain dump** există (în afara celor 21): sortează în De făcut / Dorințe și obiective / Note și idei, cu reguli în română, fără AI extern.

## Pași tehnici paraleli (nu uita de ei)

- **Pagini în engleză**: niciuna. Traducerea e făcută (inclusiv Politica și Termenii, tradusă fidel; ea trebuie completată cu datele noi).
- **Pagini vechi**: curățate (`6fcd71a`); cele legate din meniu (Luna, ziua, reflecția, Rezumatul lunii) rămân și sunt traduse.
- **Salvare automată** la jurnal (mock-ul o arăta).
- **Oferta și prețul**: pe pagina de prezentare apar `[PREȚ]`, `[NUMĂR]`. Se setează prin `ZORI_PRICE_YEAR`, `ZORI_PRICE_MONTH`, `ZORI_REFUND_DAYS`. Andreea decide: o dată pe an, lunar sau probă + abonament. Plata Stripe e construită dar oprită (`BILLING_ENFORCED`, `BILLING_CHECKOUT_ENABLED`).
- **Înainte de bani reali**: cont Stripe + entitate (PFA/SRL) + TVA, texte legale în română (inclusiv dreptul de retragere de 14 zile la conținut digital), audit de cod, teste pe PostgreSQL (`pytest --ds=core.settings_test_postgres`, 17 teste sărite local).
- **Contrast**: alb pe terracotta ≈ 4,2:1, puțin sub AA pentru text mic. Culoarea e din fișa de brand; ținem minte.
- **Idee de validare**: înainte să construiască toate cele 21 de pagini, Andreea ar putea lansa o versiune mică la preț de lansare și vedea dacă cumpără (skill `plan-validare-idee`).

## Starea la zi

- Pe `main` (live, Render): pașii 1–3 + autentificare în română. Călătoriile sunt doar pe branch până cere Andreea.
- Gata: Azi, Săptămâna, Rutine, Proiecte, Note, Anul tău, Obiective, Bucket list, Provocări, Antrenamente, Mese și rețete, Bibliotecă, Învățare, Călătorii, Obiceiuri (țintă, rețea, streak), Brain dump în română, Jurnal, autentificare/profil/ștergere cont.
- 686 de teste trec, 17 sărite (PostgreSQL).
- Migrări: 0024 obiceiuri+brain dump, 0025 ținte obiceiuri, 0026 etichete brain dump, 0027 jurnal, 0028 săptămâna, 0029 somn, 0030 rutine, 0031 proiecte, 0032 note, 0033 anul tău, 0034 obiective, 0035 bucket list, 0036 provocări, 0037 antrenamente, 0038 mese și rețete, 0039 bibliotecă, 0040 învățare, 0041 călătorii, 0042 casă, 0043 cumpărături, 0044 oameni, 0045 bani.

## Următorul pas

**Toate paginile rămase sunt gata (1–13, 15–21); pagina 14 (Glow & Ciclu) a fost anulată de Andreea.** Înainte de orice „gata": **auditul obligatoriu cu skill-ul `audit-cod-django`**, testele pe PostgreSQL, politica de confidențialitate în română și curățarea codului vechi englezesc (vezi lista de la „Rămas"; **făcut parțial: șterse `/demo/`, scorul săptămânal și graficul de productivitate, care nu mai erau legate de nicăieri**; pagina Luna, ziua, reflecția de seară, rezumatul lunii și graficul de dispoziție sunt încă LEGATE din meniu și rămân, în engleză, până decide Andreea dacă le traducem sau le scoatem).

Apoi, în ordine: ...


## Traducerea paginilor vechi în română (făcută, pe branch)

Decis de Andreea: se traduc, nu se scot. Politica de confidențialitate și Termenii s-au tradus fidel (fără schimbări de fond; singura modificare e „Emotional Planner" → „Zori").

**Făcut:** Luna (calendarul, acum cu săptămâna de la luni), ziua, reflecția de seară, Rezumatul lunii, graficul dispoziției, Cum funcționează (rescris pentru Zori), Abonament, Feedback, 404/500, Politica și Termenii; etichetele și mesajele din cod (dispoziții, culori, luni, mesaje de abonament); migrarea `0046_romanian_labels` (doar etichete).

**Rămâne ca la început (nu e vorba de traducere):** textele din politică nu menționează datele noi (oameni, călătorii, bani); trebuie completată de Andreea, `[de completat]`.


## Pagina de prezentare: idei de convingere (făcute pe branch)

Făcut: probă gratuită lângă buton, linie de încredere, un singur buton „Încep gratuit", ecrane reale (Azi, Săptămâna, Luna), card din hero care se bifează (CSS, fără script), bloc închis la culoare, efecte la hover, spațiul din dreptul întrebărilor umplut.

**Rămân ascunse până le completează Andreea** (variabile de mediu, nu se inventează nimic): `ZORI_FOUNDER_NOTE` (nota „De ce Zori", 3–4 rânduri), `ZORI_QUOTE` și `ZORI_QUOTE_BY` (un citat real, cu acordul persoanei).

Idei mari rămase: demo interactiv fără cont, momentul „răsărit" în aplicație, prima experiență ghidată, printabil gratuit (schimbă Politica: emailuri), pagina „de ce nu Notion", instalare pe telefon (PWA).

**Făcut și pe urmă pe branch:** soarele din Azi (răsare cu obiceiurile bifate; ține cont doar de obiceiuri, nu și de rutine) și pagina „Bun venit" după înscriere (`/bun-venit/`, migrarea `0048`): trei întrebări opționale, obiceiuri și rutină „Dimineața" din liste proprii, „Sar peste" mereu la îndemână. Conturile vechi nu o văd niciodată. Instalarea pe telefon (PWA): lăsată deoparte de Andreea, se poate relua oricând.

**Rundă de recenzie (vizitator și cont):** lotul 1 făcut: antet cu „Încep gratuit" pe desktop, meniu de telefon deasupra paginii, subsol cu autentificare și contact, ghid fără linkuri-capcană pentru vizitatori, „30 de zile gratis" la înscriere și în Termeni, titluri de filă fără „Zori" dublu, ghilimele „…”, data din demo. Urmează: lotul 2 (previzualizare la distribuire, 404 în același stil, pași din ghid pe mobil) și lotul 3 (decizii: contrast, structura prețurilor, resetare parolă).

**Audit, runda 2 (puncte 2, 3, 4, 6, 7):** blocarea la autentificare e acum pe (cont, adresă) cu un plafon mare pe cont, adminul se poate muta cu `ADMIN_URL` și are limită la autentificare, abonamentul Stripe se anulează la ștergerea contului ori de câte ori există, feedback are limită (10/oră, 50/persoană), adminul nu mai arată textele personale (Gânduri, Reflecție de seară, notele zilei, titlurile intervalelor). Rămân: 5 (probe repetate, decizie), 8 (contoare în memorie), 9 (comenzile de deploy în repo).
