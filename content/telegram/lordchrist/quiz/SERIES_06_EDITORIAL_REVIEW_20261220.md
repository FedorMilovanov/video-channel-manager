# @lordchrist QUIZ — Редакционный разбор Series 06 (`lordchrist-quiz-series-06.json`)

**Дата обновления:** 2026-12-21 (`arena/a0915097`); 2026-12-22 — перекалендирование по режиму владельца (PR с независимым review)
**Интеграция с execution contract:** `arena/78b2dfda` ([PR #1336](https://github.com/FedorMilovanov/video-channel-manager/pull/1336), merged into `main@c8d82608`)
**Статус исполнения:** редакционно подготовленный payload на **HOLD** (`release_authorized=false`, `candidate_digest`: `sha256:bcf9a0f68f532728c9d8bedfeb8cae2b4a6c199cc1fe023befbcdcbbd13047f9`); никаких `-editorial-signoff.json` / `-runtime.json` не создаётся до независимой человеческой `APPROVED` рецензии.

---

## 1. Назначение Series 06 и связь с Series 05

- **График (`Europe/Moscow`, `15:00 MSK`) по режиму 2026-12-22:** `2027-01-01` .. `2027-01-07` ежедневно (закрывает рождественский интенсив до `07.01` включительно сразу после финала `Series 05 v2` `2026-12-31`), затем `2027-01-09` / `01-11` / `01-13` с шагом 2 дня — переход к режиму «раз в 2–3 дня»; 3 recovery-вопроса `Series 04` идут после `Series 07` на `2027-02-04` / `02-06` / `02-08`. Шаг внутри серии смешанный (1–3 дня), что разрешено контрактом cadence от 2026-12-22.
- **Источники и баланс ответов:** 4 `historical_only` (`#01`, `#03`, `#06`, `#09`), 1 `mixed_source` (`#08`), 5 библейских (`#02`, `#04`, `#05`, `#07`, `#10`); индексы `[1, 0, 2, 3, 1, 3, 2, 0, 2, 1]` (`{0: 2, 1: 3, 2: 3, 3: 2}`, без соседних повторов и коротких циклов).
- **Технические пределы Telegram `sendPoll`:** 0 `*`, все варианты `25–87` симв. (`<100`), сырые объяснения `128–172` симв. (`raw+20 <= 192`), рендер с `Проверь себя ещё!` — `145–189 / 200`.

| # | Дата (`15:00 MSK`) | `publication_id` | Категория | Правильный ответ | Ссылка после `\n\n` |
|---|---|---|---|---|---|
| 1 | `2027-01-01` | `lordchrist-quiz-s06-chronography-354` | Early Church / Calendar | 2 (`index 1`) | `Chronogr. 354, Dep. mart.` |
| 2 | `2027-01-02` | `lordchrist-quiz-s06-micah-david-shepherd` | Scripture / LXX | 1 (`index 0`) | `Мих. 5:2, 4; 2 Цар. 5:2; Мф. 2:6` |
| 3 | `2027-01-03` | `lordchrist-quiz-s06-augustine-march25-dec25` | Patristics | 3 (`index 2`) | `Августин, О Троице IV.5.9` |
| 4 | `2027-01-04` | `lordchrist-quiz-s06-magi-paidion-brephos` | Scripture / Greek Lexis | 4 (`index 3`) | `Мф. 2:11; Лк. 2:16–17` |
| 5 | `2027-01-05` | `lordchrist-quiz-s06-katalyma-pandocheion` | Scripture / Greek Lexis | 2 (`index 1`) | `Лк. 2:7; 10:34; 22:11` |
| 6 | `2027-01-06` | `lordchrist-quiz-s06-dionysius-anno-domini` | Church History / Computus | 4 (`index 3`) | `Dionys. Exig. Ep. ad Petron.` |
| 7 | `2027-01-07` | `lordchrist-quiz-s06-anna-84-years` | Scripture / Syntax | 3 (`index 2`) | `Лк. 2:36–37` |
| 8 | `2027-01-09` | `lordchrist-quiz-s06-luke-acts-censuses` | Mixed / History & Luke | 1 (`index 0`) | `Лк. 2:1–2; Деян. 5:37; Jos. Ant. 18.1` |
| 9 | `2027-01-11` | `lordchrist-quiz-s06-december-25-theories` | Historiography | 3 (`index 2`) | `Oxf. Handb. Christmas, ch. 2` |
| 10 | `2027-01-13` | `lordchrist-quiz-s06-matthew2-prophets-plural` | Scripture / Formula | 2 (`index 1`) | `Мф. 2:23; Ис. 11:1` |

---

## 2. Верифицированные первичные источники

1. **`chronography-354`**: Хронограф 354 года — *Fasti Philocali* (гражданский календарь: `VIII Kal. Ian. N. Invicti CM XXX`) vs *Depositio martyrum* (церковный список, слой ок. 336 г.: `VIII kal. Ian. natus Christus in Betleem Iudeae`).
2. **`micah-david-shepherd`**: `Мф. 2:6` (`ὅστις ποιμανεῖ τὸν λαόν μου τὸν Ἰσραήλ`) и `2 Цар. 5:2` LXX (`σὺ ποιμανεῖς τὸν λαόν μου τὸν Ἰσραήλ`, ср. `1 Пар. 11:2`), соединённые с пророчеством `Мих. 5:2 (LXX 5:1)`.
3. **`augustine-march25-dec25`**: Августин, *De Trinitate* IV.5.9 (`PL 42, 894`): предание о зачатии и страданиях Христа 25 марта (`VIII Kal. Apr.`) и рождении через 276 дней 25 декабря (`VIII Kal. Ian.`).
4. **`magi-paidion-brephos`**: `Мф. 2:11` (`παιδίον`) vs `Лк. 2:16–17` (`βρέφος` у пастухов в яслях и сразу `παιδίον` в следующем стихе; ср. `Лк. 1:41` `βρέφος` в утробе).
5. **`katalyma-pandocheion`**: `Лк. 2:7` (`κατάλυμα`), `Лк. 10:34` (`πανδοχεῖον` — платный постоялый двор у доброго самарянина) и `Лк. 22:11` (`κατάλυμα` — гостевая комната при горнице `ἀνάγαιον`).
6. **`dionysius-anno-domini`**: Дионисий Малый, *Liber de Paschate* (525 г.), письмо епископу Петрониусу (`PL 67, 19–20`): *«noluimus circulis nostris memoriam impii et persecutoris innectere, sed magis elegimus ab incarnatione Domini nostri Jesu Christi annorum tempora praenotare»* — отказ от александрийской эры Диоклетиана (248 г. = 532 г. н.э.).
7. **`anna-84-years`**: `Лк. 2:36–37` (NA28: `καὶ αὐτὴ χήρα ἕως ἐτῶν ὀγδοήκοντα τεσσάρων`, вариант `ὡς ἐτῶν`) — синтаксическая неоднозначность между «до 84 лет возраста» и «84 года вдовства». Синодальная формулировка «вдова лет восьмидесяти четырёх» сама по себе не определяет уверенно длительность вдовства; утверждение, что перевод выбрал второй вариант, удалено.
8. **`luke-acts-censuses`**: `Лк. 2:1–2` vs `Деян. 5:37` (восстание Иуды Галилеянина «во дни переписи» 6 г. н.э., ср. Иосиф Флавий, *Ant.* 18.1.1) — показывает осведомлённость самого Луки о переписи 6 г. н.э.
9. **`december-25-theories`**: *Oxford Handbook of Christmas* (2020), ch. 2 (P. Bradshaw) / H. Förster: «вычислительная» гипотеза (отсчёт 9 мес. от 25 марта) vs «историко-религиозная» (христианская полемика с римским *Sol Invictus*).
10. **`matthew2-prophets-plural`**: `Мф. 2:23` (`ὅπως πληρωθῇ τὸ ῥηθὲν διὰ τῶν προφητῶν ὅτι Ναζωραῖος κληθήσεται`) — единственная в `Мф. 1–2` формула цитирования во мн. ч. («через пророков», а не `διὰ τοῦ προφήτου`), указывающая на общую пророческую тему (обычно сближается с евр. *nēṣer* в `Ис. 11:1`).

---

## 3. Статус release intake и недостающие условия (HOLD сохранён)

| Условие до допуска (`lordchrist-quiz-series-06`) | Текущий статус | Ответственный владелец |
|---|---|---|
| 1. Редакционная `APPROVED` рецензия PR от отличного от автора рецензента (`OWNER`/`MEMBER`/`COLLABORATOR`) под `candidate_digest=sha256:bcf9a0f68f532728c9d8bedfeb8cae2b4a6c199cc1fe023befbcdcbbd13047f9` | Не выполнено | Рецензент-человек (`FedorMilovanov`) |
| 2. Явное снятие `HOLD` в `telegram_editorial_hold.py` (`Series 06`) и создание `lordchrist-quiz-series-06-editorial-signoff.json` + `-runtime.json` | Не выполнено (на `HOLD`) | Владелец / координатор (`FedorMilovanov`) |
| 3. Завершение `Series 05` (`2027-01-09`), переключение `active-series.json` и однократный `register-future` на `state/lordchrist-telegram` | Ожидает очереди (после `2027-01-09`) | Исполнитель QUIZ (`arena/a0915097`) |



## Поправка карточки 7: возраст Анны

Формулировка Синодального перевода — «вдова лет восьмидесяти четырех» ([Лк. 2:36–37](https://www.bible.net.ua/en/translation/nasb/42/2/37/)); она не называет прямо ни возраст вступления в брак, ни 84 года именно вдовства. В [толковании Лопухина](https://bible.by/father/42/2/36/) приведено прочтение «84-х лет от роду». Утверждение о выборе Синодального перевода и приблизительном возрасте 105 лет удалено. Это уточнение ассистента, не независимый человеческий signoff; серия остаётся на HOLD.


## Уточнения карточек 3 и 10

Августин сообщает предание о зачатии и страданиях 25 марта и рождении 25 декабря ([«О Троице» IV.5](http://www.logoslibrary.org/augustine/trinity/0405.html)); из одного этого свидетельства нельзя вывести происхождение самого праздника. В Мф. 2:23 связь «Назорея» с еврейским словом «отрасль» (Ис. 11:1) — гипотеза, а не бесспорная цитата; альтернативы и ограничения рассмотрены в [Tyndale Bulletin 69.1](https://www.tyndalebulletin.org/article/27650-he-shall-be-called-a-nazarene-the-non-citation-of-matthew-2-23.pdf). Пояснения карточек уточнены; это проверка ассистента, независимая приёмка ещё нужна.
