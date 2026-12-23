# @lordchrist QUIZ — Редакционный разбор Series 07 (`lordchrist-quiz-series-07.json`)

**Дата обновления:** 2026-12-21 (`arena/a0915097`); 2026-12-22 — перекалендирование по режиму владельца (PR с независимым review)
**Интеграция с execution contract:** `arena/78b2dfda` ([PR #1336](https://github.com/FedorMilovanov/video-channel-manager/pull/1336), merged into `main@c8d82608`); правка `isaiah9` по [PR #1380](https://github.com/FedorMilovanov/video-channel-manager/pull/1380) / `#1009#issuecomment-7920091424`
**Статус исполнения:** редакционно подготовленный payload на **HOLD** (`release_authorized=false`, `candidate_digest`: `sha256:c7054345418821d2ed51ec3fb5f5808ca460e5981c68786937bd29616732129f`); никаких `-editorial-signoff.json` / `-runtime.json` не создаётся до независимой человеческой `APPROVED` рецензии.

---

## 1. Место в сквозном календаре и баланс

- **График (`Europe/Moscow`, `15:00 MSK`, шаг 2 дня) по режиму 2026-12-22:** `2027-01-15` .. `2027-02-02` — продолжает попразднство Богоявления через 2 дня после финала `Series 06` (`2027-01-13`) и завершает рождественско-богоявленский цикл `02.02`. Нерождественские recovery-слоты `Series 04` идут следом на `2027-02-04` / `02-06` / `02-08`.
- **Связь с резервом `SERIES_05_THEOLOGY_RESERVE_20261220.json`:** исходные 8 `s05-*` карточек оставлены в сохранности в `SERIES_05_THEOLOGY_RESERVE_20261220.json`, а их догматические темы для `Series 07` переработаны на уровень текстологии, идиом оригинала и раннехристианской экзегезы (плюс добавлены `Иер. 31:15–17`, `Кассиан X.2` и `Златоуст 386/387`).
- **Источники и ключи:** 2 `historical_only` (`#02`, `#06`), 8 библейских; индексы `[2, 0, 3, 1, 0, 2, 3, 1, 2, 1]` (`{0: 2, 1: 3, 2: 3, 3: 2}`, без соседних повторов и коротких циклов).

| # | Дата (`15:00 MSK`) | `publication_id` | Категория | Правильный ответ | Ссылка после `\n\n` |
|---|---|---|---|---|---|
| 1 | `2027-01-15` | `lordchrist-quiz-s07-rachel-weeping-hope` | Scripture / Context | 3 (`index 2`) | `Иер. 31:15–17; Мф. 2:18` |
| 2 | `2027-01-17` | `lordchrist-quiz-s07-cassian-egypt-epiphany` | Early Church / Liturgy | 1 (`index 0`) | `Кассиан, Собес. X.2` |
| 3 | `2027-01-19` | `lordchrist-quiz-s07-isaiah9-father-eternity` | Scripture / LXX (Alexandrinus) | 4 (`index 3`) | `Ис. 9:6–7` |
| 4 | `2027-01-21` | `lordchrist-quiz-s07-hebrews2-seed-abraham` | Scripture / Soteriology | 2 (`index 1`) | `Евр. 2:14–17` |
| 5 | `2027-01-23` | `lordchrist-quiz-s07-jesus-and-emmanuel-names` | Scripture / Christology | 1 (`index 0`) | `Мф. 1:21–23; Ис. 7:14` |
| 6 | `2027-01-25` | `lordchrist-quiz-s07-chrysostom-antioch-386` | Patristics / History | 3 (`index 2`) | `Златоуст, На Рожд. 1` |
| 7 | `2027-01-27` | `lordchrist-quiz-s07-simeon-servant-light` | Scripture / OT Echo | 4 (`index 3`) | `Лк. 2:30–32; Ис. 49:6` |
| 8 | `2027-01-29` | `lordchrist-quiz-s07-galatians4-woman-and-law` | Scripture / Christology | 2 (`index 1`) | `Гал. 4:4–5` |
| 9 | `2027-01-31` | `lordchrist-quiz-s07-philippians2-kenosis-grammar` | Scripture / Greek Syntax | 3 (`index 2`) | `Флп. 2:6–8` |
| 10 | `2027-02-02` | `lordchrist-quiz-s07-titus2-two-epiphanies` | Scripture / Eschatology | 2 (`index 1`) | `Тит. 2:11–13` |

---

## 2. Правка слота #3 (`lordchrist-quiz-s07-isaiah9-father-eternity`)

- По замечанию из `PR #1380` (`quiz-s07-isaiah9-correction-20261221.md`, источник [Brenton / LXX2012, Ис. 9:6](https://ebible.org/eng-lxx2012/ISA09.htm)) и директиве `#1009#issuecomment-7920091424` прежняя формулировка `LXX — «Отец будущего века»` заменена на точное различение основного текста Брэнтона (`«Посланник великого совета»`) и примечания к Александрийскому кодексу (`«Отец будущего века»`).
- Сохранены исходные баланс ответов (`correct_option_index: 3`, цикл `{0:2, 1:3, 2:3, 3:2}`) и строгие лимиты Telegram `sendPoll` (вопрос `189 / 300`, варианты `18–28 / <100`, сырое объяснение `156 / 180`, с CTA `173 / 200`).

## 3. Статус release intake и недостающие условия (HOLD сохранён)

| Условие до допуска (`lordchrist-quiz-series-07`) | Текущий статус | Ответственный владелец |
|---|---|---|
| 1. Редакционная `APPROVED` рецензия PR от отличного от автора рецензента (`OWNER`/`MEMBER`/`COLLABORATOR`) под `candidate_digest=sha256:c7054345418821d2ed51ec3fb5f5808ca460e5981c68786937bd29616732129f` | Не выполнено | Рецензент-человек (`FedorMilovanov`) |
| 2. Явное снятие `HOLD` в `telegram_editorial_hold.py` (`Series 07`) и создание `lordchrist-quiz-series-07-editorial-signoff.json` + `-runtime.json` | Не выполнено (на `HOLD`) | Владелец / координатор (`FedorMilovanov`) |
| 3. Завершение `Series 05` и `Series 06`, переключение `active-series.json` и однократный `register-future` на `state/lordchrist-telegram` | Ожидает очереди (после `2027-01-19`) | Исполнитель QUIZ (`arena/a0915097`) |



## 4. Исправление карточки 4: Евр. 2:16

Вопрос теперь спрашивает о противопоставлении ангелов и семени Авраамова; он не объявляет спорное значение «восприемлет» единственным. В Синодальном переводе стоит «восприемлет», тогда как современные переводы передают ἐπιλαμβάνεται как «помогает»; [параллельные переводы Евр. 2:16](https://biblehub.com/multi/hebrews/2-16.htm). Евр. 2:14 отдельно говорит о причастности плоти и крови. Пересмотр карточки выполнен ассистентом, не независимым рецензентом; HOLD неизменен.


## 5. Златоуст и граница географического утверждения

По свидетельству проповеди праздник стал известен «нам» менее чем за десять лет; формулировка кандидата ограничена Антиохией, а не утверждает, что ни в одном месте Востока дата не была известна раньше. Сравнение проповеди и датировок: [Journal of Ecclesiastical History](https://www.cambridge.org/core/journals/journal-of-ecclesiastical-history/article/travelling-festivals-in-late-antiquity-how-christmas-came-to-the-greek-east/14E309530669870F53A47E440CBE7C77). Это не независимый человеческий review.
