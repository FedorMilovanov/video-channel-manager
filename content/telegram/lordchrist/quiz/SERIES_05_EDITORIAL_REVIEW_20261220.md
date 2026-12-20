# @lordchrist QUIZ — Продвинутая смешанная Series 05, резерв богословских вопросов и отдельный recovery S04

**Дата обновления:** 2026-12-20 (`arena/a0915097`, с учётом редакционных указаний владельца [#1342#issuecomment-7890459142](https://github.com/FedorMilovanov/video-channel-manager/pull/1342#issuecomment-7890459142) и [#1342#issuecomment-7890482890](https://github.com/FedorMilovanov/video-channel-manager/pull/1342#issuecomment-7890482890))
**Интеграция с execution contract:** `arena/78b2dfda` ([PR #1336](https://github.com/FedorMilovanov/video-channel-manager/pull/1336))
**Статус исполнения:** редакционно подготовленный payload на **HOLD** (`release_authorized=false`); никаких поддельных `-editorial-signoff.json` / `-runtime.json` не создаётся до независимой человеческой `APPROVED` рецензии в PR на `main`.

---

## 1. Структура и баланс новой смешанной Series 05 (`lordchrist-quiz-series-05.json`)

- **Размер серии:** 10 карточек `layout: "v2"`, `trainer_cta: true` (кликабельный `Проверь себя ещё!` с `https://t.me/milovanovaibot?startapp=v1_tg_quiz__home`, проверены `explanation_entities` и длина `<= 200` символов).
- **Свежий календарь (`Europe/Moscow`, шаг ровно 48 часов в `13:00 MSK`):** `2026-12-23` .. `2027-01-10` (не пересекается со стартом Charnock V4 `2026-12-22`).
- **Сложность (аудитория — библейски грамотные читатели, 0 тривиальных):** `20% medium` (2), `50% hard` (5), `30% expert` (3).
- **Тематический микс (перемешан по календарю):**
  - Scripture & theology (~40%): `#02` Магнификат и Песнь Анны, `#05` Матфей (`οἰκία`) vs Лука (`φάτνη`), `#10` Левит 12 и жертва в Лк. 2 (также связан с `#07` Лк. 2:1–5).
  - Early church history (~30%): `#01` Хронограф 354 / *Depositio martyrum*, `#06` вычислительная vs историко-религиозная гипотезы 25 декабря, `#09` Григорий Богослов, Слова 38 и 40.
  - Biblical cultural context (20%): `#03` `κατάλυμα` vs `πανδοχεῖον`, `#07` римская перепись при Августе и Квиринии (`Лк. 2:1–5`; `Jos. Ant. 18.1`).
  - Traditions, hymns & calendar (20%): `#04` Амвросий Медиоланский *Veni, redemptor gentium*, `#08` юлианское 25 декабря 2100 г. → григорианское 8 января 2101 г. и новоюлианский календарь.
- **Контракт источников:** для исторических/патристических/календарных вопросов добавлено опциональное поле `historical_references` в `LordchristQuizSpec` без фиктивных `scripture_references` и без изменения существующего renderer и прежних SHA-дайджестов.

| # | Дата (`13:00 MSK`) | `publication_id` | Категория | Сложность | Правильный ответ | Ссылка в `explanation` |
|---|---|---|---|---|---|---|
| 1 | `2026-12-23` | `lordchrist-quiz-s05-chronography-354` | Early Church History | expert | 1 (`index 0`) | `Chronogr. 354, Dep. mart.` |
| 2 | `2026-12-25` | `lordchrist-quiz-s05-magnificat-ot-matrix` | Scripture / Theology | medium | 3 (`index 2`) | `Лк. 1:46–55; 1 Цар. 2:1–10.` |
| 3 | `2026-12-27` | `lordchrist-quiz-s05-katalyma-pandocheion` | Biblical Cultural Context | hard | 2 (`index 1`) | `Лк. 2:7; 10:34; 22:11.` |
| 4 | `2026-12-29` | `lordchrist-quiz-s05-ambrose-veni-redemptor` | Traditions / Hymns | hard | 4 (`index 3`) | `Амвросий, Veni redemptor.` |
| 5 | `2026-12-31` | `lordchrist-quiz-s05-matthew-luke-chronology` | Scripture / Theology | medium | 1 (`index 0`) | `Мф. 2:1–16; Лк. 2:7–16.` |
| 6 | `2027-01-02` | `lordchrist-quiz-s05-december-25-theories` | Early Church History | hard | 3 (`index 2`) | `Oxf. Handb. Christmas, ch. 2.` |
| 7 | `2027-01-04` | `lordchrist-quiz-s05-augustus-census-syntax` | Biblical Cultural Context | hard | 2 (`index 1`) | `Лк. 2:1–5; Jos. Ant. 18.1.` |
| 8 | `2027-01-06` | `lordchrist-quiz-s05-julian-2100-calendar` | Traditions / Calendar | expert | 4 (`index 3`) | `Greg. Bull Inter gravissimas.` |
| 9 | `2027-01-08` | `lordchrist-quiz-s05-nazianzen-orations-38-40` | Early Church History | expert | 1 (`index 0`) | `Григорий Богослов, Сл. 38.3; 40.` |
| 10 | `2027-01-10` | `lordchrist-quiz-s05-leviticus12-luke2-offering` | Scripture / Theology | hard | 3 (`index 2`) | `Лев. 12:2–8; Лк. 2:22–24.` |

---

## 2. Первичные и академические источники (не для публикации)

1. **`chronography-354`**: *Chronographus anni CCCLIIII*, Part 6 (Calendar of Philocalus: 25 Dec `N. INVICTI CM XXX`, без упоминания Митры) и Part 12 (*Depositio martyrum*: `VIII kal. Ian. natus Christus in Betleem Iudeae`); издание T. Mommsen (MGH Chronica Minora I), [tertullian.org](https://www.tertullian.org/fathers/chronography_of_354_12_depositions_martyrs.htm); обзор R. W. Burgess & T. C. Schmidt ([DOI: 10.1163/15700720-12341243](https://doi.org/10.1163/15700720-12341243)). Различать дату самой компиляции (**354 г.**) и реконструируемую основу римского списка (**ок. 336 г.**).
2. **`magnificat-ot-matrix`**: [Лк. 1:46–55](https://bible.by/syn/42/1/) и [1 Цар. 2:1–10](https://bible.by/syn/9/2/) (LXX *1 Βασιλειῶν* 2:1–10). Лексические и структурные параллели песни Марии с молитвой Анны.
3. **`katalyma-pandocheion`**: [Лк. 2:7](https://bible.by/syn/42/2/), [Лк. 22:11](https://bible.by/syn/42/22/), [Лк. 10:34–35](https://bible.by/syn/42/10/). Различение лексики `κατάλυμα` («гостевая комната» / место ночлега, ср. рядом `ἀνάγαιον` «горница» в Лк. 22:12) и коммерческого `πανδοχεῖον` (`πανδοχεύς`); при этом не объявляется одна современная реконструкция двухкомнатного крестьянского дома единственно доказанным фактом.
4. **`ambrose-veni-redemptor`**: Амвросий Медиоланский, *Intende, qui regis Israel* / *Veni, redemptor gentium* (ок. 386 г. в Милане в антиарианской борьбе), строфа *«Procedat e thalamo suo... geminae gigas substantiae»* (ср. Августин и цитата папы Целестина I на Римском соборе 430 г. против несторианства).
5. **`matthew-luke-chronology`**: [Мф. 2:1–16](https://bible.by/syn/40/2/) (`οἰκία`, «Отрок» `παιδίον`, число, имена и царский сан `μάγοι` не названы) и [Лк. 2:7–16](https://bible.by/syn/42/2/) (`φάτνη`, пастухи). Строгое различение того, что прямо говорит библейский текст, и того, что добавила поздняя иконографическая традиция, без навязывания жёсткой хронологии.
6. **`december-25-theories`**: Paul F. Bradshaw, «The Dating of Christmas: The Early Church», *The Oxford Handbook of Christmas* (2020), [DOI: 10.1093/oxfordhb/9780198831464.013.2](https://doi.org/10.1093/oxfordhb/9780198831464.013.2); T. C. Schmidt, *Vigiliae Christianae* 69 (2015), [DOI: 10.1163/15700720-12341243](https://doi.org/10.1163/15700720-12341243); [Encyclopaedia Romana: Sol Invictus](https://penelope.uchicago.edu/encyclopaedia_romana/calendar/invictus.html). Обе гипотезы (*Calculation* 25 марта → 25 декабря у Ипполита/Юлия Африкана vs *History of Religions* / *Sol Invictus*) остаются предметом научной дискуссии; Сатурналии проходили 17–23 декабря, а не 25-го.
7. **`augustus-census-syntax`**: [Лк. 2:1–5](https://bible.by/syn/42/2/) (`ἀπογραφή`, `πρώτη`) и Иосиф Флавий, *Иудейские древности* 18.1 (перепись Квириния 6 г. н.э.). Честная фиксация филологической дискуссии вокруг `πρώτη` без искажения исторических свидетельств.
8. **`julian-2100-calendar`**: булла *Inter gravissimas* (1582 г., **вековые годы**, не кратные 400, пропускают високосный день в григорианском стиле, оставаясь високосными в юлианском): 2100 г. увеличивает разрыв с 13 до **14 дней**, поэтому юлианское 25 декабря 2100 г. = григорианское **8 января 2101 г.**; новоюлианские православные церкви (Константинопольская, Элладская, Румынская, Болгарская и др.) празднуют **25 декабря**.
9. **`nazianzen-orations-38-40`**: свт. Григорий Богослов, *Слово 38* («На Богоявление, или на Рождество Христово», 38.3 — 380 г., Константинополь), *Слово 39* и *Слово 40* (январь 381 г., крещенский цикл; *NPNF* Ser. 2, Vol. 7). В Слове 38.3 Григорий буквально объясняет «два имени одной реальности» — рождение Сына во плоти и есть Феофания (Богоявление).
10. **`leviticus12-luke2-offering`**: [Лев. 12:2–8](https://bible.by/syn/3/12/) и [Лк. 2:22–24](https://bible.by/syn/42/2/). Сорок дней очищения (7 + 33); пара птиц — предусмотренная Лев. 12:8 замена годовалого агнца при нехватке средств, что указывает на скромный достаток семьи (без неутверждённых хронологических допущений о времени визита волхвов).

---

## 3. Сохранение резерва, дедуп истории и отдельные 3 пропуска Series 04

- **Резерв 8 богословских вопросов:** сохранён в `content/telegram/lordchrist/quiz/SERIES_05_THEOLOGY_RESERVE_20261220.json` без потери карточек и библейских разборов.
- **Дедуп:** 0 совпадающих `publication_id` и 0 повторов вопросов среди всех 40 исторических карточек (`city-of-palms`, `book-without-gods-name`, `series-01..04`) и 5 леджеров `state/lordchrist-telegram`.
- **Три старых пропуска Series 04 (строго отдельно):**
  - Манифест: `content/telegram/lordchrist/quiz/SERIES_04_SKIPPED_RECOVERY_HANDOFF_20261220.json`
  - Standalone specs (`2027-01-12`, `2027-01-14`, `2027-01-16` в `13:00 MSK`): `lordchrist-quiz-recovery-s04-melchizedek-greater.json`, `lordchrist-quiz-recovery-s04-one-sacrifice.json`, `lordchrist-quiz-recovery-s04-adam-christ.json`.
  - 5 опубликованных слотов Series 04 (`#1639`, `#1641`, `#1646`, `#1649`, `#1655`) исключены из повторения.
