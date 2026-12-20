# @lordchrist QUIZ — Продвинутая смешанная Series 05, резервы и отдельный recovery S04

**Дата обновления:** 2026-12-20 (`arena/a0915097`, с учётом редакционных указаний владельца [#1342#issuecomment-7890459142](https://github.com/FedorMilovanov/video-channel-manager/pull/1342#issuecomment-7890459142), [#1342#issuecomment-7890482890](https://github.com/FedorMilovanov/video-channel-manager/pull/1342#issuecomment-7890482890) и [#1342#issuecomment-7891016908](https://github.com/FedorMilovanov/video-channel-manager/pull/1342#issuecomment-7891016908))
**Интеграция с execution contract:** `arena/78b2dfda` ([PR #1336](https://github.com/FedorMilovanov/video-channel-manager/pull/1336))
**Статус исполнения:** редакционно подготовленный payload на **HOLD** (`release_authorized=false`, `candidate_digest`: `sha256:0c0d3b753b915c3678a818a8db70221f950e26ca042447a1d6441136d780518f`); никаких поддельных `-editorial-signoff.json` / `-runtime.json` не создаётся до независимой человеческой `APPROVED` рецензии в PR на `main`.

---

## 1. Структура и баланс обновлённой Series 05 (`lordchrist-quiz-series-05.json`)

- **Размер серии:** 10 карточек `layout: "v2"`, `trainer_cta: true` (кликабельный `Проверь себя ещё!` с `https://t.me/milovanovaibot?startapp=v1_tg_quiz__home`, `explanation_entities` проверены, длина после рендера `135–175 / 200` символов, даже при `+20` не превышает `178`).
- **Свежий календарь (`Europe/Moscow`, шаг 48 часов в `13:00 MSK`):** `2026-12-23` .. `2027-01-10`.
- **Сложность:** `20% medium` (`#08`, `#10`), `50% hard` (`#03`, `#05`, `#06`, `#07`, `#09`), `30% expert` (`#01`, `#02`, `#04`), **0 тривиальных**.
- **Баланс правильных ответов:** `0: 2`, `1: 2`, `2: 3`, `3: 3` (порядок `2, 1, 3, 1, 3, 0, 2, 3, 2, 0`, без подряд идущих повторов).
- **Тематический микс:** Scripture & theology (40%): `#02`, `#05`, `#07`, `#10`; Biblical cultural context & Greek text (20%): `#03` (и `#07` по Торе); Early church history (20%): `#01`, `#09`; Traditions, hymns, iconography & calendar (30%): `#04` (mixed-source Пс. 18:6 + Амвросий), `#06` (mixed-source Ис. 1:3 + Ориген), `#08` (юлианский сдвиг 2100→2101).
- **Схема источников (`historical_references`):** полностью согласована с `#1336` (для исторических вопросов без вымышленных `scripture_references`, для mixed-source — обе реальные ссылки в последней строке после `\n\n`).

| # | Дата (`13:00 MSK`) | `publication_id` | Категория | Сложность | Правильный ответ | Ссылка после `\n\n` |
|---|---|---|---|---|---|---|
| 1 | `2026-12-23` | `lordchrist-quiz-s05-chronography-354` | Early Church History | expert | 3 (`index 2`) | `Chronogr. 354, Dep. mart.` |
| 2 | `2026-12-25` | `lordchrist-quiz-s05-micah-david-shepherd` | Scripture / Theology | expert | 2 (`index 1`) | `Мих. 5:2; 2 Цар. 5:2; Мф. 2:6` |
| 3 | `2026-12-27` | `lordchrist-quiz-s05-magi-paidion-brephos` | Biblical Context / Greek | hard | 4 (`index 3`) | `Мф. 2:11; Лк. 2:16–17` |
| 4 | `2026-12-29` | `lordchrist-quiz-s05-ambrose-gigas-psalm18` | Hymns / Theology | expert | 2 (`index 1`) | `Пс. 18:6; Амвросий, Veni redemptor` |
| 5 | `2026-12-31` | `lordchrist-quiz-s05-magnificat-hannah-vow` | Scripture / Theology | hard | 4 (`index 3`) | `1 Цар. 1:11; Лк. 1:48` |
| 6 | `2027-01-02` | `lordchrist-quiz-s05-ox-ass-manger-tradition` | Traditions / Iconography | hard | 1 (`index 0`) | `Ис. 1:3; Ориген, Гом. на Лк. 13` |
| 7 | `2027-01-04` | `lordchrist-quiz-s05-leviticus12-two-birds` | Biblical Context / Torah | hard | 3 (`index 2`) | `Лев. 12:6–8; Чис. 18:16; Лк. 2:24` |
| 8 | `2027-01-06` | `lordchrist-quiz-s05-julian-2100-to-2101` | Traditions / Calendar | medium | 4 (`index 3`) | `Greg. Bull Inter gravissimas` |
| 9 | `2027-01-08` | `lordchrist-quiz-s05-nazianzen-theophany-38` | Early Church History | hard | 3 (`index 2`) | `Григорий Богослов, Сл. 38.3` |
| 10 | `2027-01-10` | `lordchrist-quiz-s05-galatians4-two-sendings` | Scripture / Theology | medium | 1 (`index 0`) | `Гал. 4:4–6` |

---

## 2. Первичные и академические источники (не для публикации)

1. **`chronography-354`**: *Chronographus anni CCCLIIII*, Part 6 (*Fasti Philocali*: 25 Dec `N. INVICTI CM XXX`) и Part 12 (*Depositio martyrum*: `VIII kal. Ian. natus Christus in Betleem Iudeae`), [tertullian.org](https://www.tertullian.org/fathers/chronography_of_354_12_depositions_martyrs.htm); R. W. Burgess & T. C. Schmidt ([DOI: 10.1163/15700720-12341243](https://doi.org/10.1163/15700720-12341243)). Различать дату самой компиляции (**354 г.**) и реконструируемую (но не строго бесспорную) римскую основу (**ок. 336 г.**).
2. **`micah-david-shepherd`**: [Мф. 2:6](https://bible.by/syn/40/2/), [Мих. 5:2](https://bible.by/syn/33/5/) (евр. 5:1,3), [2 Цар. 5:2](https://bible.by/syn/10/5/) и [1 Пар. 11:2](https://bible.by/syn/13/11/) (LXX: `σὺ ποιμανεῖς τὸν λαόν μου τὸν Ἰσραήλ` и `ἡγούμενος`). Соединение пророчества о Вифлееме с царственно-пастырским обетованием Давиду.
3. **`magi-paidion-brephos`**: [Мф. 2:11](https://bible.by/syn/40/2/) (`τὸ παιδίον`) и [Лк. 2:16–17](https://bible.by/syn/42/2/) (`τὸ βρέφος κείμενον ἐν τῇ φάτνῃ` в 2:16 и сразу `περὶ τοῦ παιδίου τούτου` в 2:17). Один лишь выбор слова `παιδίον` у Матфея не доказывает возраст на момент прихода волхвов.
4. **`ambrose-gigas-psalm18`**: Амвросий Медиоланский, *Intende, qui regis Israel* / *Veni, redemptor gentium* (строфа 5: *«Procedat e thalamo suo... geminae gigas substantiae, alacris ut currat viam»*) и [Пс. 18:6](https://bible.by/syn/19/18/) (LXX / Вульгата: *«tamquam sponsus procedens de thalamo suo, exsultavit ut gigas ad currendam viam»*).
5. **`magnificat-hannah-vow`**: [Лк. 1:48](https://bible.by/syn/42/1/) (`ὅτι ἐπέβλεψεν ἐπὶ τὴν ταπείνωσιν τῆς δούλης αὐτοῦ`) и [1 Цар. 1:11](https://bible.by/syn/9/1/) (LXX: `ἐὰν ἐπιβλέπων ἐπιβλέψῃς ἐπὶ τὴν ταπείνωσιν τῆς δούλης σου`). Предродовая молитва Анны, предшествующая песни 1 Цар. 2:1–10.
6. **`ox-ass-manger-tradition`**: [Ис. 1:3](https://bible.by/syn/23/1/) (LXX: `φάτνη`) и Ориген, *Гомилии на Евангелие от Луки* 13 (ок. 235 г., PG 13, 1832C — сопоставление яслей с волом и ослом как чистым и нечистым животными), а также позднее Пруденций (*Cathemerinon* 11.81–84) и *Евангелие Псевдо-Матфея* 14 (присоединившее чтение [Авв. 3:2](https://bible.by/syn/35/3/) LXX).
7. **`leviticus12-two-birds`**: [Лев. 12:6–8](https://bible.by/syn/3/12/), [Чис. 18:16](https://bible.by/syn/4/18/) и [Лк. 2:22–24](https://bible.by/syn/42/2/). По Лев. 12:8 вторая птица заменяла агнца всесожжения при нехватке средств, а другая оставалась жертвой за грех; денежный выкуп первенца (5 сиклей по Чис. 18:16) — отдельный закон Торы.
8. **`julian-2100-to-2101`**: булла *Inter gravissimas* (1582 г., вековые годы, не кратные 400). После февраля 2100 г. разница стилей вырастет с 13 до 14 дней, переводя юлианское 25 декабря 2100 г. на **8 января 2101 г.**
9. **`nazianzen-theophany-38`**: свт. Григорий Богослов, *Слово 38* («На Богоявление, или на Рождество Христово», 38.3 — 380 г., Константинополь; SC 358). Буквальное объяснение «двух имён одной реальности»: Бог явился (`ἐφάνη`) людям через рождение Сына во плоти.
10. **`galatians4-two-sendings`**: [Гал. 4:4–6](https://bible.by/syn/55/4/). Два параллельных посланничества (`ἐξαπέστειλεν ὁ θεός`): Сына (искупление подзаконных для усыновления) и Духа Сына (в сердца уже усыновлённых с воззванием «Авва, Отче!»).

---

## 3. Резервы, дедуп истории и отдельные 3 пропуска Series 04

- **Резерв 8 богословских вопросов:** сохранён в `content/telegram/lordchrist/quiz/SERIES_05_THEOLOGY_RESERVE_20261220.json` (`RESERVE_HOLD_FOR_FUTURE_SERIES`).
- **Дополнительный рождественский резерв для Series 06+:** 3 уже выверенные карточки (`katalyma-pandocheion`, `december-25-theories`, `augustus-census-syntax`) сохранены в `content/telegram/lordchrist/quiz/SERIES_06_CHRISTMAS_RESERVE_20261220.json` (`RESERVE_HOLD_FOR_FUTURE_SERIES`).
- **Дедуп:** 0 совпадающих `publication_id` и 0 повторов вопросов среди всех 40 исторических карточек, 8 богословских резервных и 3 карточек Series 06 резерва.
- **Три старых пропуска Series 04 (строго отдельно):**
  - `SERIES_04_SKIPPED_RECOVERY_HANDOFF_20261220.json` и 3 standalone specs (`2027-01-12`, `2027-01-14`, `2027-01-16` в `13:00 MSK`), 5 опубликованных слотов `Series 04` исключены.
