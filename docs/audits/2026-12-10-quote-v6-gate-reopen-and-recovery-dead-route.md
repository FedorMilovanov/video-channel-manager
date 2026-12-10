# VID-4 · Направление C-завершение: гейт quote-v6 действительно открыт, а маршрут восстановления — мёртв

**Дата:** 10.12.2026 · **Проверяющий:** независимый аудитор (Arena), направление **C** (publication state machine)
**`main`:** `9df758446` (PR #1220 слит 07:47:44Z) · **локальный HEAD:** `10cf6cc7`
**Режим:** read-only. Ноль provider-вызовов, ноль записей в state, ноль dispatch, ноль изменений кода.
Все измерения — на копиях в `/tmp`, реальные файлы не изменялись.

---

## 0. Зачем этот документ

Предыдущие аудиты (`2026-11-30-telegram-queue-stall-analysis.md`) объяснили ноябрьскую остановку
причинами A (лаг cron), B (редакционный HOLD) и C (истёкшие календари). Я проверял **C** —
механизм состояния публикации: можно ли вообще возобновить публикацию, и что происходит, если
один провайдерский эффект стал неоднозначным.

Две вещи, которые я нашёл и которые в предыдущих отчётах **не** зафиксированы:

1. **Положительный результат, требующий исправления чужого вывода.** Гейт quote-v6 больше не в
   состоянии «никогда не откроется». Он открыт, проверен по правилам самого гейта и уже работал.
2. **Дефект (P2).** Единственный маршрут восстановления для `publication-ledger.json`
   (`lordchrist-reconcile-provider-outcome.yml`) **не может загрузить свой собственный ledger**:
   он указывает на неархивированную копию очереди, тогда как ledger привязан к архивной.
3. **Дефект (P2).** У лейна quote-v6 **нет вообще никакого** маршрута восстановления: и generic
   reconcile, и `telegram_cli resolve` жёстко привязаны к `verified-30-posts.json`, а ledger v6
   привязан к очереди, **которой нет ни одним файлом на диске** — она пересобирается из release.
4. **Дефект (P2).** Любой одиночный неоднозначный исход (`unknown/may_exist`) в лейне quote-v6 —
   это **глобальный** стоп всей очереди, при 8 ещё не потраченных постах.

Пункт 1 важен не меньше дефектов: он снимает ложную предпосылку «очередь не откроется никогда»,
которая иначе ведёт к неверному приоритету работ.

---

## 1. Главный положительный результат: гейт quote-v6 открыт и это доказано исполнением

Утверждение предыдущего аудита (§3.1): «Активаций — 0 … Без второго аккаунта/бота очередь из
18 цитат не откроется никогда».

Проверено на `9df7584`:

| Факт | Значение | Источник |
|---|---|---|
| `quote-v6-semantic-activation-v1.json` `entries` | **18** (не 0) | файл на `main` |
| `acceptance_mode` у всех 18 | `owner_publish_first_post_publication_human_review` | там же |
| review-строки, проходящие предусловия publish-first | **18/18** | сверка `quote-v6-semantic-review-v1.json` |
| PR #1148 | `merged_at=2026-11-30T19:04:08Z`, `base=main`, `merge_commit_sha=d3b68e70…` — совпадает с грантами | GitHub API |
| комментарий-решение владельца `7287596085` | автор `FedorMilovanov`, ссылка на `/pull/1148#`, тело содержит «publish-first editorial acceptance» | GitHub API |

Гейт переведён в режим publish-first коммитом `febbeafa` (**2026-11-30 19:42:46Z**), то есть
**после** отчёта от 30.11. Ключевое: старая ветка проверки (требующая ревьюера ≠ автора) в этом
режиме не применяется — `_verify_owner_publish_first_grant` (`scripts/lordchrist_quote_v6_semantic_gate.py:218`)
проверяет решение владельца в PR #1148, а не второй аккаунт.

**Исполнение, а не чтение.** Я вызвал настоящий `require_semantic_approval` на настоящей очереди,
без сети (провайдер-free):

```
post: lordchrist-watson-contentment-nature
  current main (activation=18 grants)     -> PASS (dispatch proceeds)
  pre-30-Nov state (0 grants) [synthetic] -> HOLD: no independent acceptance for …
```

Один и тот же пост: при текущем `main` — **PASS**, при откате активации к пустому списку — **HOLD**.
Это корректный положительный контроль: механизм работает в обе стороны, и он открыт.

**Подтверждение в проде.** После слияния гейта лейн опубликовал 9 постов
(`01,03,04,05,06,07,08,09 Dec` + ручной `30 Nov`). В ledger остаются **9 pending, у всех 9 есть
грант** (`pending_without_grant = []`). То есть очередь не заблокирована — она расходуется по
одному посту в сутки.

> **Вывод для приоритизации:** «починить гейт, иначе никогда» — неверная задача. Гейт не является
> причиной остановки после 30.11 и не требует работ. Требуют работ пункты ниже.

---

## 2. P2 · `lordchrist-reconcile-provider-outcome.yml` не может прочитать свой ledger

Это **единственный** workflow с настоящим маршрутом `resolve`/`apply` для
`content/telegram/lordchrist/publication-ledger.json`. Проверено: ни один другой workflow не
вызывает `telegram_cli resolve` для этого ledger.

| Что | Значение |
|---|---|
| workflow | `.github/workflows/lordchrist-reconcile-provider-outcome.yml:39-43` |
| `QUEUE_PATH` | `content/telegram/lordchrist/verified-30-posts.json` (:39) |
| digest этой очереди на `main` | `sha256:a3e5bd757b49996f5db27d46427ce3e6909ce1cf8146d41f6bd316081a2065dd` |
| digest, зашитый в ledger на state-ветке | `sha256:43518f50844b92230dd3854c363e86f0075347e31ed266f0ecad9c92b48d1b20` |
| очередь с таким digest | `content/telegram/lordchrist/archived-old-queues/verified-30-posts.json` |
| когда очередь была перемещена в архив | коммит `55c674eb`, **2026-10-28T17:32:25Z** |

Первый же шаг, который трогает ledger (шаг «Verify exact unresolved persisted dispatch evidence»,
`:114-134`), падает **до** любого provider-вызова и до любой записи состояния:

```
load_ledger(publication-ledger.json, verified-30-posts.json)
  -> queue digest differs from the immutable digest recorded in the ledger
load_ledger(publication-ledger.json, archived-old-queues/verified-30-posts.json)
  -> OK
```

**Почему это не «просто ошибка в моём окружении».** Правильная пара (архивная очередь +
`publication-ledger.json`) загружается **успешно** — значит файлы согласованы, неверен только путь в
workflow. Соседний workflow делает ровно правильно и служит эталоном:
`lordchrist-telegram-poster.yml:46,83` задаёт
`PREDECESSOR_QUEUE_PATH: content/telegram/lordchrist/archived-old-queues/verified-30-posts.json`
и валидирует predecessor-ledger именно против него (`:574-578`). То есть в репозитории уже есть
верная константа; reconcile-файл её не получил.

**Масштаб.** Этот маршрут — последняя линия обороны против «неоднозначной публикации».
Сейчас в `publication-ledger.json` 30 записей, все терминальные, поэтому дефект **латентен**.
Он срабатывает в тот момент, когда он нужен: при первом же `dispatching/unknown/may_exist`.
Тогда восстановление невозможно ни через reconcile (падает на digest), ни через `telegram_cli
resolve` из другого workflow — такого вызова не существует.

**Граница доказательства.** Я не могу прочитать `vars.LORDCHRIST_APPROVED_QUEUE_DIGEST` (403) и не
запускал этот workflow (запрещено). Утверждение «он никогда не запускался» подтверждается пустым
списком runs через API. Остаточная неопределённость: неизвестно, какое значение лежит в `vars`;
если оно равно архивному digest, workflow упадёт ещё раньше — на шаге «Validate exact recovery
request» (`:98-104`), где очередь сравнивается с `vars`. **При любом значении `vars` зелёный
проход невозможен**: либо `vars` ≠ файл (падение на :98-104), либо `vars` = файл, и тогда падение
на :114-134 из-за ledger. Это делает вывод устойчивым к недоступному секрету.

---

## 3. P2 · У лейна quote-v6 нет ни одного маршрута восстановления

Ledger v6 (`quote-v6-publication-ledger.json`) привязан к
`sha256:125d6164a455046c82b58fc19c4f154dd402d12e64a1d3e8ec696b53a95c6b61`.

Этот digest **не соответствует ни одному файлу-очереди на диске**:

```
queue files under content/ matching …125d6164 → NONE
```

Он **пересобирается** из release-файлов в рантайме (`scripts/lordchrist_quote_v6_publisher.py:60,296`;
`release_and_queue`), и пересборка даёт ровно этот digest (проверено: `match: True`). Архитектурно
это правильно — очередь не должна быть редактируемым артефактом. Но следствие: любые инструменты,
которые принимают **путь к файлу очереди**, к v6 неприменимы по определению.

| Инструмент | Принимает | Применим к v6? |
|---|---|---|
| `lordchrist-reconcile-provider-outcome.yml` | `QUEUE_PATH` = `verified-30-posts.json` | **нет** |
| `telegram_cli resolve` (`src/video_channel_manager/telegram_cli.py:102-109`) | `--queue <path>` | **нет** (нет workflow-вызова, и очередь не файл) |
| `scripts/lordchrist_quote_v6_publisher.py` | `prepare`/`send`/`init` | **нет** `resolve` |

`main()` в v6-паблишере (`:808-862`) знает команды `validate, init, migrate*, skip-blocked, prepare,
send` — **`resolve` отсутствует**. `skip-blocked` (`:772`) — не восстановление: он требует
`rights_clearance != documented_cleared` и работает только с `pending`, а не с `unknown`.

**Что это значит на практике.** Если `send()` в v6 попадёт в `except Exception` (таймаут, обрыв,
несовпадение текста/сущностей) — а он специально, и это правильно, ставит
`state=unknown, provider_effect=may_exist` (`:432-440`) — то запись остаётся неразрешимой
средствами репозитория. Разрешить её может только ручная правка защищённой state-ветки, что прямо
запрещено процессом.

**Масштаб на сегодня: 0.** Проверил все 18 ledger-файлов Lordchrist на state-ветке:
`nonterminal (dispatching/unknown/failed) = 1`, и этот один — research-v2
(`three-preachers-numbers`), который **нейтрализован** `retirement.json` (см. §5). В
`quote-v6-publication-ledger.json`: 21 `published/verified` + 9 `pending/impossible`, **0**
неразрешимых. То есть дефект латентный, но он единственный: цена срабатывания — остановка лейна.

---

## 4. P2 · Одиночный неоднозначный исход останавливает всю очередь, а не один пост

`strict_next_post` (`src/video_channel_manager/telegram_state.py:184-207`) при обходе на первой
записи, которая не `pending` и не `published/skipped`, возвращает `None`:

```python
if entry.state != "pending":
    return None, f"strict queue blocked by {post.publication_id} in state {entry.state}"
```

Проверено исполнением на реальной очереди v6 (единственное изменение — одна запись переведена в
`unknown/may_exist`, как это делает сам `send()`):

```
BASELINE   next candidate = lordchrist-watson-contentment-nature
AFTER ONE ambiguous provider outcome
           -> post=None reason='strict queue blocked by … in state unknown'
daily_slot_closed_reason -> None          # это НЕ причина; блокировка именно в strict_next_post
Pending items still unspent: 8
```

`prepare()` в воркфлоу в этом случае печатает `prepared=false` и делает `exit 3`, а шаг
«Preflight…» трактует `result==3` как **no-op → success** (`lordchrist-quote-v6-publisher.yml:256-286`).
Итог: все последующие запуски зелёные, ни одна публикация не выходит, и ничто не кричит.

**Это то же самое «зелёное ≠ опубликовано», что уже задокументировано (VID-2/VID-3), но здесь оно
возникает из state machine, а не из расписания.** Fail-closed сам по себе верен: ставить более
поздний пост вперёд нельзя, иначе нарушится порядок и автор-ротация. Дефект не в блокировке, а в
отсутствии маршрута выхода (§3) — блокировка становится постоянной.

---

## 5. Положительный результат: research-v2 нейтрализован корректно (снят мой собственный невывод)

В ходе работы мой первый негативный контроль для retirement-механизма дал
`BLOCKED: invalid active Telegram queue` — то есть падал **не** на проверяемой защите, а на
загрузчике. Это был не вывод, а артефакт неверной фикстуры. Перепроверено на настоящих путях:

```
WITHOUT retirement -> BLOCKED: research=lordchrist-research-three-preachers-numbers
WITH retirement    -> CLEAR   unresolved: {'research': ()}
```

Retirement (`content/telegram/lordchrist/research-v2/retirement.json`) действительно снимает
блокировку cross-track guard, и делает это единственным корректным способом: `retired_no_replay`,
`provider_retry_forbidden=true`, `successor_activation_authorized=false`. Остальные 4 записи остаются
`pending/impossible` и никого не блокируют (guard проверяет только `unknown/may_exist`).

`load_lordchrist_research_retirement` привязывает 12 полей провенанса и отказывает, если идентичность
сообщения уже заявлена. Это правильный механизм «retire, never replay». **Не трогать.**

---

## 6. Что я проверил и НЕ подтвердил (обязательные негативные результаты)

Аудитор обязан отделять «не нашёл» от «не бывает». Это места, где моя гипотеза не выдержала данных.

| Гипотеза | Результат | Почему |
|---|---|---|
| **Trigger delivery падает (19%)** | **ОПРОВЕРГНУТО — ошибка моего знаменателя** | Я взял текущие 7 cron на весь период. История файла: 1 cron (`a6f295d7`) → 2 (`d3249090`) → 5 (`bf04e166`, 30.11 20:48) → 7 (`333a07e0`, 02.12 17:25). Пересчёт по фактическому набору: **100 прогонов против 104 номинальных слотов = 96.2% доставки**. |
| **26.8 мин ожидания = конкуренция за группу `lordchrist-telegram-publisher`** | **ОПРОВЕРГНУТО** | Интервальный overlap-тест по 387 прогонам четырёх workflow с этой группой: во время ожидания run `48109124807` **ни один** другой член группы не исполнялся. Это ожидание **раннера**, не lock-конкуренции. |
| **Ожидание перед `send` — опасное окно** | **НЕ ПОДТВЕРЖДЕНО** | `prepared_at_utc == attempted_at_utc` во всех 21 случаях (`telegram_state.py:422` берёт `now`, переданный в `prepare_next`). Проверка «истёк 15-минутный dispatch» (`lordchrist_quote_v6_publisher.py:385`) практически не срабатывает. Шаги send не ретраятся. Риск есть, но я его **не реализовал** — натягивать P-уровень не буду. |
| **Ledger сломан / дрейфует** | **ОПРОВЕРГНУТО** | 21/21 консистентны: intent-коммит → provider-вызов → outcome-коммит, разброс 5–8 с. Push в state не проигрывал гонку. |
| **Очередь v6 застряла на гейте** | **ОПРОВЕРГНУТО** | См. §1: 9 pending, у всех грант, 9 публикаций после 30.11. |

---

## 7. Измерение стадий (что именно медленно и что именно нет)

Разложение по стадиям для лейна quote-v6, n=21 фактических публикаций, точные UTC-метки из
GitHub API и из state-ветки. MSK = UTC+3.

| Стадия | min | median | max | Вердикт |
|---|---|---|---|---|
| S1 событие → старт прогона | 0.0 мин | 0.0 мин | 0.0 мин | не является узким местом |
| S2 старт прогона → старт job (**ожидание**) | 2 с | **3 с** | **1608 с** | **доминирует**: 79% всей латентности |
| S3 checkout+CLI+CI-гейт | — | ~25 с | ~40 с | шум |
| S4 `prepare` (preflight+intent+рендер) | — | **2 с** | 3 с | не узкое место |
| S5 push intent в state | — | **2 с** | 3 с | не узкое место |
| S6 повторная проверка CI перед send | — | **1 с** | 2 с | не узкое место |
| S7 `sendMessage` (провайдер) | — | **1–2 с** | 2 с | не узкое место |
| S8 push outcome в state | — | **2 с** | 3 с | не узкое место |
| Telegram attempt → durable receipt | 3.1 с | 5.2 с | 8.4 с | здоровое |

Два «длинных» прогона: `48109124807` — 1608 с ожидания / 35 с работы; `43602202954` — 458 с / 27 с.
В обоих случаях работа занимает полминуты. **Медленное — это получение раннера, а не наш код и не
провайдер.**

Платформенная доставка (cron → создание события) на фактических наборах cron: медиана **3.09 ч**,
максимум **7.83 ч**, 81% прогонов приходят позже чем через час после своего cron. Публикации
сдвинуты на **+1.7 … +12.8 ч** относительно 10:00 MSK; за 21 публикацию только **1** в пределах
±1 ч. Это уже зафиксировано как VID-1 и здесь только подтверждается независимым замером.

---

## 8. Ошибка в чужом отчёте, которую я обязан исправить

`docs/audits/2026-11-30-telegram-queue-stall-analysis.md` §0 утверждает: «последняя автоматическая
публикация в @lordchrist — 19.11, всё после — ручной `workflow_dispatch`».

На `9df7584` это **неверно**: между 30.11 и 09.12 вышло 9 постов, из них **8 автоматических по
schedule** (`01,03,04,05,06,07,08,09 Dec`; `vendor 30 Nov` — ручной). Прогоны: `46701424414`,
`47068579247`, `47286342162`, `47520136328`, `47629545519`, `47792859385`, `48109124807`,
`48303726355`.

Причина расхождения — отчёт писался 30.11 и описывал состояние на тот момент; гейт открылся в тот
же день в 19:42Z. Формулировка «всё после — ручное» ошибочна как утверждение о настоящем и не должна
переиспользоваться.

**Важная деталь про 10-дневный разрыв (20–29.11).** В эти дни было **20 schedule-прогонов**,
и **все 20 — `success`**. Публикаций — ноль. Это не «прогоны не приходили» и не «падали»: лейн
корректно отказывал на гейте и делал `exit 3` → шаг помечался success. Причина разрыва — гейт
(закрыт до 30.11 19:42Z), а не доставка триггеров. Это уточняет, но не отменяет выводы коллег о
причине A для **других** лейнов (Charnock, Shorts, Milovi) — там окна узкие и промах реален.

---

## 9. Приоритеты (что реально требует работ)

| # | P | Класс | Дефект | Что делать (без патча) |
|---|---|---|---|---|
| 1 | **P2** | Workflow | reconcile-воркфлоу указывает на неархивированную очередь (§2) | Взять константу из `lordchrist-telegram-poster.yml:46` — она уже верна; либо удалить воркфлоу как дубль, если его роль исполняет poster-путь. Сначала выяснить, какое значение в `vars`, и удалить двойной источник истины. |
| 2 | **P2** | Product (state machine) | нет `resolve` для v6 и для ledger с пересобираемой очередью (§3) | Один маршрут восстановления, принимающий **digest** (а не путь), либо явная фиксация: восстановление v6 — ручное и требует отдельного процесса. Не добавлять второй reconcile. |
| 3 | **P2** | Product | одиночный `unknown` останавливает всю очередь (§4) | Не ослаблять fail-closed. Обеспечить срабатывание **сигнала** (не «зелёный no-op») при `strict queue blocked`. |
| 4 | P3 | Audit Harness | `attempted_at_utc` дублирует `prepared_at_utc` (§6) | Если нужна метрика «prepared→send», писать отдельную метку в `send()`; иначе честно считать, что стадия не измеряется. |

**Чего делать НЕ надо.** Не расширять окна, не добавлять backfill, не ослаблять `strict_next_post`,
не заводить второй reconcile-воркфлоу, не редактировать `lordchrist-charnock-scheduled-reissue.yml`
(байт-пин, VID-3). Не «чинить» гейт — он работает.

---

## 10. Тесты и критерии приёмки (только требования, без кода)

| Тест | Критерий |
|---|---|
| T1 | `load_ledger(publication-ledger.json, <queue из workflow>)` проходит успешно в CI на `main`. Сейчас: падает. |
| T2 | Один и тот же `<queue>` используется и в проверке `vars`, и в `load_ledger` — тест ловит расхождение констант между воркфлоу. |
| T3 | Для каждого ledger на state-ветке существует исполняемый маршрут `resolve` **или** документированное явное исключение с указанием процесса. Сейчас: v6 — маршрута нет. |
| T4 | Запись `unknown/may_exist` в очереди приводит к **не-зелёному** результату, называющему `publication_id`. Сейчас: `success`. |
| T5 | Негативный контроль retirement (реальные пути, не `verified-30-posts.json`): без `retirement.json` — BLOCKED, с ним — CLEAR. Проходит. |

---

## 11. Границы доказательства / UNKNOWN / HOLD

- **HOLD (нет данных):** `vars.LORDCHRIST_APPROVED_QUEUE_DIGEST` — 403. Вывод §2 устойчив к любому
  его значению, но конкретную точку падения назвать нельзя.
- **HOLD:** логи прогонов из sandbox недоступны; всё измерено по метаданным API (timestamps, steps,
  conclusions) и по файлам, не по stdout. Причины `failure` в 13 прогонах 06.11–08.12 я **не**
  наблюдал и не приписываю им причин.
- **UNKNOWN:** 13 `failure`-прогонов 06.11–08.12 — вне области этого документа; для quote-v6 это
  отдельная задача, и выводы о них я не делаю.
- **UNKNOWN:** почему 08.12 ожидание раннера длилось 1608 с — интервального overlap нет, значит это
  не группа; конкретная причина на стороне GitHub недоступна.
- **Не проверялось:** другие каналы (milovi, svodka), YouTube/Instagram/VK, Windows Task Scheduler.
- **Не изменялось:** ни один файл продукта, тестов, воркфлоу, state-ветки, ledger, очереди, календаря.
  Все эксперименты — на копиях в `/tmp`.

---

## 12. Воспроизведение

```bash
# §2 — reconcile не может загрузить свой ledger
PYTHONPATH=src:. python - <<'PY'
import subprocess, tempfile
from pathlib import Path
from video_channel_manager.telegram_publisher import load_queue, load_ledger
BR='origin/state/lordchrist-telegram'
git=lambda *a: subprocess.run(['git',*a],capture_output=True,text=True).stdout
tmp=Path(tempfile.mkdtemp()); led=tmp/'l.json'
led.write_text(git('show',f'{BR}:content/telegram/lordchrist/publication-ledger.json'))
load_ledger(led, load_queue(Path('content/telegram/lordchrist/verified-30-posts.json')))            # падает
load_ledger(led, load_queue(Path('content/telegram/lordchrist/archived-old-queues/verified-30-posts.json')))  # OK
PY

# §3 — у ledger v6 нет файла-очереди на диске
PYTHONPATH=src:. python - <<'PY'
from pathlib import Path
import scripts.lordchrist_quote_v6_publisher as pub
from video_channel_manager.telegram_publisher import load_queue
q=pub.release_and_queue(Path('.').resolve()); print(q.digest)   # sha256:125d6164…
hits=[]
for p in Path('content').rglob('*.json'):
    try:
        if load_queue(p).digest == q.digest: hits.append(p)
    except Exception:
        pass
print(hits)   # [] — ни один файл-очередь на диске не совпадает
PY

# §4 — одиночный unknown останавливает очередь
PYTHONPATH=src:. python - <<'PY'
import subprocess
from pathlib import Path
from video_channel_manager.telegram_models import TelegramLedger
from video_channel_manager.telegram_state import strict_next_post
import scripts.lordchrist_quote_v6_publisher as pub
BR='origin/state/lordchrist-telegram'
raw=subprocess.run(['git','show',f'{BR}:content/telegram/lordchrist/quote-v6-publication-ledger.json'],capture_output=True,text=True).stdout
q=pub.release_and_queue(Path('.').resolve()); led=TelegramLedger.model_validate_json(raw)
post,_=strict_next_post(q,led); print('baseline', post.publication_id)
e=led.entries[post.publication_id]; e.state='unknown'; e.provider_effect='may_exist'
print('after one unknown ->', strict_next_post(q,led))
PY
```

---

## 13. Итог

- **Положительно:** гейт quote-v6 открыт — доказано исполнением гейта (PASS/HOLD контроль) и
  подтверждено 8 автоматическими публикациями после слияния. Механизм retirement research-v2
  корректен. Ledger-дисциплина v6 (21/21) чистая. Провайдер и запись receipt — быстрые и исправные.
- **Дефекты:** маршрут восстановления `publication-ledger.json` не может загрузить свой ledger
  (P2, латентный, устойчив к недоступному `vars`); у лейна v6 нет маршрута восстановления вообще
  (P2, латентный); одиночный `unknown` даёт «зелёный» глобальный стоп (P2, латентный).
- **Единственное реально медленное место** — получение раннера (79% латентности, до 26.8 мин);
  не наш код, не провайдер, не группа concurrency.
- **Исправлено в чужих выводах:** «19% доставки» — моя ошибка знаменателя (факт 96.2%);
  «активаций 0, никогда не откроется» — неверно на `9df7584`.

---

## 14. Дополнение: проверка «дубликатов» и SINGLE WRITER (пусто, но это результат)

Последняя непроверенная ось мандата — дублированные публикации и единственный писатель.
Проверено, дефектов нет. Фиксирую как **положительный** результат и как явную границу.

### 14.1 Три поколения successor — это цепочка миграции, а не дубликат

`successor`, `successor-depth-v2`, `successor-depth-v3` — один и тот же семейный корпус из 60
цитат, 58/60 payload совпадают между v2 и v3. Соблазнительная гипотеза «одно и то же опубликовано
дважды» **опровергнута**: это вложенные снапшоты.

| ledger | published | message_id |
|---|---|---|
| `successor-publication-ledger.json` | 14 | 1534…1557 |
| `successor-depth-v2-publication-ledger.json` | 17 | 1534…1567 |
| `successor-depth-v3-publication-ledger.json` | 30 | 1534…(30 значений) |

Начало списка идентично, `published_at_utc` у общей записи совпадает до наносекунд
(`2026-09-19T10:56:04.324165Z`). Каждое поколение — надмножество предыдущего, а не вторая отправка.

Перекрытие payload с **уже опубликованным** лейном quote-v6 (21 публикация) — **0** во всех трёх
семействах. То есть 60 successor-цитат редакционно не пересекаются с 30 карточками quote-v6.
Это снимает гипотезу «две очереди несут один текст».

### 14.2 Пайплайны-«сироты» действительно не могут опубликовать

`successor-depth-v3` (30 published / 30 pending) описывается в отчёте коллег как «очередь-сирота»:
её исполнитель `publish-next` в `lordchrist-telegram-poster.yml` отключён (`false &&`, retired 06.11).
Проверено по конфигурации: ни один workflow не запускает для неё send, а `lordchrist-release-backlog.yml`
имеет `permissions: contents: read` и читает ledger только для отчёта. Подтверждено.

### 14.3 SINGLE WRITER — группы concurrency согласованы

Все writer-workflow Lordchrist используют **одну** группу `lordchrist-telegram-publisher`
(12 воркфлоу: quote-v6, quiz-04, telegram-poster, telegraph-poster, shorts4, charnock-scheduled-reissue,
charnock-corrections, charnock-editorial-correction, historical-editorial-approval,
reconcile-provider-outcome). Единственный workflow с собственной группой —
`lordchrist-charnock-qc-reissue.yml` (`group: lordchrist-charnock-qc-reissue`) — является
**read-only по собственному контракту** (`scripts/charnock_telegraph_qc_reissue.py:4`: «не создавать
и не править Telegraph-страницы, не писать в Telegram»), поэтому отдельная группа корректна и
единственного писателя не нарушает.

Проверено и по факту: интервальный overlap-тест по 387 прогонам группы (см. §6) не нашёл ни одного
случая параллельного исполнения двух членов группы.

### 14.4 Пины дайджестов в guard — здоровы (проверка того же класса, что VID-3)

`lordchrist_cross_track_effect_guard.py:17-22` содержит три захардкоженных digest. Это тот же класс
риска, что байт-пин Charnock-workflow (VID-3): молчаливый дрейф при правке контента. Пересобрал
артефакты штатными билдерами:

| пин | пересобрано | совпадает |
|---|---|---|
| `DEPTH_QUEUE_DIGEST` (depth-v2) | `build_depth_runtime_queue` → `c2ad28bb…` | **да** |
| `DEPTH_V3_QUEUE_DIGEST` (depth-v3) | `build_depth_v3_runtime_queue` → `8d7dfd23…` | **да** |
| `SUCCESSOR_QUEUE_DIGEST` (v1-корпус) | это digest, который сам билдер depth-v2 требует как `SOURCE_V1_QUEUE_DIGEST` (`telegram_quote_depth.py:634`) | **согласован** |

**Моя собственная ошибка, исправленная здесь:** сначала я собрал v1-корпус через
`build_depth_runtime_queue` и получил `c2ad28bb…`, то есть digest depth-v2, и это выглядело как
расхождение с пином `6c983579…`. Ошибка была в выборе билдера: `build_depth_runtime_queue` — это
**билдер depth-v2**, он лишь требует v1-корпус на входе. После правильного выбора все три пина
сходятся. Ложного дефекта не зафиксировано.

### 14.5 Границы этого дополнения

- Дубликаты проверены на уровне **payload digest и message_id** внутри лейнов Lordchrist. Совпадение
  текста с сообщениями **других каналов** (milovi, svodka, VK, Instagram) не проверялось.
- Опубликованные записи successor-семейства **не** сверялись с публичной лентой: 30 message_id
  относятся к сентябрю–октябрю, публичный readback ограничен недавним окном ленты `t.me/s`. Поэтому
  вывод «нет дубликатов» опирается на ledger-консистентность, а не на внешнее наблюдение.
- Ничего не изменялось: только чтение файлов, пересборка очередей в памяти, чтение публичных страниц.
