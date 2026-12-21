# @lordchrist QUIZ — Редакционный разбор Series 07 (`lordchrist-quiz-series-07.json`)

**Дата обновления:** 2026-12-21 (`arena/a0915097`)
**Интеграция с execution contract:** `arena/78b2dfda` ([PR #1336](https://github.com/FedorMilovanov/video-channel-manager/pull/1336))
**Статус исполнения:** редакционно подготовленный payload на **HOLD** (`release_authorized=false`, `candidate_digest`: `sha256:3c6d2ab9250fa33b74c2a17b491a5097ff5d139456235283636f86763b400fb0`); никаких `-editorial-signoff.json` / `-runtime.json` не создаётся до независимой человеческой `APPROVED` рецензии.

---

## 1. Место в сквозном календаре и баланс

- **График (`Europe/Moscow`, `13:00 MSK`, ежедневный шаг 24 ч):** `2027-01-19` .. `2027-01-28` — открывается в праздник Богоявления (Крещения) сразу после `Series 06` (`2027-01-09` .. `2027-01-18`) и полностью завершает рождественско-богоявленский цикл в январе, не уходя в февраль. Нерождественские recovery-слоты `Series 04` (`2027-01-30` / `02-01` / `02-03`) вынесены после завершения `Series 07`.
- **Связь с резервом `SERIES_05_THEOLOGY_RESERVE_20261220.json`:** исходные 8 `s05-*` карточек оставлены в сохранности в `SERIES_05_THEOLOGY_RESERVE_20261220.json`, а их догматические темы для `Series 07` переработаны на уровень текстологии, идиом оригинала и раннехристианской экзегезы (плюс добавлены `Иер. 31:15–17`, `Кассиан X.2` и `Златоуст 386/387`).
- **Источники и ключи:** 2 `historical_only` (`#02`, `#06`), 8 библейских; индексы `[2, 0, 3, 1, 0, 2, 3, 1, 2, 1]` (`{0: 2, 1: 3, 2: 3, 3: 2}`, без соседних повторов и коротких циклов).

| # | Дата (`13:00 MSK`) | `publication_id` | Категория | Правильный ответ | Ссылка после `\n\n` |
|---|---|---|---|---|---|
| 1 | `2027-01-19` | `lordchrist-quiz-s07-rachel-weeping-hope` | Scripture / Context | 3 (`index 2`) | `Иер. 31:15–17; Мф. 2:18` |
| 2 | `2027-01-20` | `lordchrist-quiz-s07-cassian-egypt-epiphany` | Early Church / Liturgy | 1 (`index 0`) | `Кассиан, Собес. X.2` |
| 3 | `2027-01-21` | `lordchrist-quiz-s07-isaiah9-father-eternity` | Scripture / Hebrew & LXX | 4 (`index 3`) | `Ис. 9:6–7` |
| 4 | `2027-01-22` | `lordchrist-quiz-s07-hebrews2-seed-abraham` | Scripture / Soteriology | 2 (`index 1`) | `Евр. 2:14–17` |
| 5 | `2027-01-23` | `lordchrist-quiz-s07-jesus-and-emmanuel-names` | Scripture / Christology | 1 (`index 0`) | `Мф. 1:21–23; Ис. 7:14` |
| 6 | `2027-01-24` | `lordchrist-quiz-s07-chrysostom-antioch-386` | Patristics / History | 3 (`index 2`) | `Златоуст, На Рожд. 1` |
| 7 | `2027-01-25` | `lordchrist-quiz-s07-simeon-servant-light` | Scripture / OT Echo | 4 (`index 3`) | `Лк. 2:30–32; Ис. 49:6` |
| 8 | `2027-01-26` | `lordchrist-quiz-s07-galatians4-woman-and-law` | Scripture / Christology | 2 (`index 1`) | `Гал. 4:4–5` |
| 9 | `2027-01-27` | `lordchrist-quiz-s07-philippians2-kenosis-grammar` | Scripture / Greek Syntax | 3 (`index 2`) | `Флп. 2:6–8` |
| 10 | `2027-01-28` | `lordchrist-quiz-s07-titus2-two-epiphanies` | Scripture / Eschatology | 2 (`index 1`) | `Тит. 2:11–13` |
