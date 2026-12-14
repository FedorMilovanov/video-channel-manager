# @lordchrist · какие окна закончились отправкой, 1–13 декабря 2026

**17 из 20 закрытых окон подтверждены журналами: Quote V6 — 12/13, Quiz S04 — 5/7.** В трёх остальных окнах нет даже пересечения с видимым запуском по расписанию соответствующего процесса. Ни один из 11 упавших запусков по расписанию не пришёлся на эти три окна. Причина отсутствия запуска внутри окна неизвестна. Это аудит двух очередей, а не всех сообщений канала.

[140 запусков и их исходы (CSV)](2026-12-14-lordchrist-delivery.csv) · [снимок состояния](https://github.com/FedorMilovanov/video-channel-manager/tree/7c0e8c2fd3b1785716d5a2412f1d01b26b62e0da/content/telegram/lordchrist) · код `1e541625b2f6a68934b476fe0d643a679ed7b5ba`. Все времена ниже и в CSV — **UTC**, МСК = UTC+3. Время в таблице сокращено до секунд. Срез по `created_at` с 01.12 00:00:00 до 14.12 04:50:00. Утро 14-го до открытия Quote и будущая викторина 15-го не входят в знаменатель.

## Окна и квитанции

В ячейке — число запусков `schedule`, пересекающих окно, время подтверждения по ledger и ID Telegram. Время создания запуска не заменяет время публикации. Прочерк — викторина не планировалась.

| Декабрь | Quote · 07:00–18:00 | Quiz · 10:00–16:00 |
|---|---|---|
| 01 | 1 · 17:18:37 · [#1635](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46701424414) | **0 · нет квитанции** |
| 02 | **0 · нет квитанции** | — |
| 03 | 2 · 08:40:40 · [#1638](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/47068579247) | 1 · 12:27:53 · [#1639](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/47105795731) |
| 04 | 4 · 07:05:35 · [#1640](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/47286342162) | — |
| 05 | 5 · 12:32:09 · [#1642](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/47520136328) | 2 · 11:14:29 · [#1641](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/47513401162) |
| 06 | 5 · 08:46:38 · [#1643](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/47629545519) | — |
| 07 | 3 · 09:43:50 · [#1645](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/47792859385) | 2 · 12:32:12 · [#1646](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/47817373793) |
| 08 | 3 · 17:09:03 · [#1647](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48109124807) | — |
| 09 | 2 · 12:39:25 · [#1648](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48303726355) | 2 · 12:58:37 · [#1649](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48306715829) |
| 10 | 1 · 15:18:30 · [#1651](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48578502513) | — |
| 11 | 1 · 16:19:24 · [#1652](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48823512751) | **0 · нет квитанции** |
| 12 | 1 · 15:32:51 · [#1653](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48992021517) | — |
| 13 | 1 · 14:23:08 · [#1654](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/49120962772) | 1 · 14:33:10 · [#1655](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/49122025746) |

### Три разных случая без квитанции

- **Quiz 01.12, `melchizedek-greater`.** Предыдущий запуск №2 — ручной, завершён ещё 30.11. №3 — ручная валидация 00:36. Первый видимый `schedule` [№4](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46703843619) создан в 17:30:01, через 1:30:01 после дедлайна. В [17:30:36](https://github.com/FedorMilovanov/video-channel-manager/commit/da2727ce7ff8313aebc75afa1ff0170739b1fb13) зафиксирован `skipped/impossible` до отправки. Ни намерения, ни ID сообщения.
- **Quote 02.12.** [№56](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46806252360) и [№57](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46812324817) дали `scheduled_slot_not_open_yet`; последний job закончился в 05:04:23. Ручной [№58](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46964171732) в 20:30:56 — только перепривязка очереди, [сохранена в 20:47:49](https://github.com/FedorMilovanov/video-channel-manager/commit/800f3c601dee614cd99292948296f9e9adc895ba). Следующий [№59](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/46987207883) создан в 22:39:46 и остановился на проверке CI. Он не мог закрыть уже истёкшее окно. Дополнительные триггеры 10:00 и 12:00 UTC появились [после закрытия окна](https://github.com/FedorMilovanov/video-channel-manager/pull/1186), их нельзя задним числом учитывать как действовавшие 2-го. Это пробел дневного покрытия, **не** подтверждённый пропуск конкретной карточки: у V6 последовательная очередь и нет назначения ID на эту дату. Не создавать долг на повтор.
- **Quiz 11.12, `one-sacrifice`.** [№43](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48704182948) завершил проверку допуска в 03:14:06 без запуска writer. [№44](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48826094758) создан в 16:32:24, через 32:24 после дедлайна. [В 16:36:18](https://github.com/FedorMilovanov/video-channel-manager/commit/778347519fe75ad8995b2cb425f6aeef412c9668) сохранён второй `skipped/impossible`. В обоих случаях Quiz шаг `Nothing due` относится к выбору **после** снятия просроченной карточки. Зелёный статус не закрывает восстановление. Связь запуска с пропуском установлена по коммиту состояния и аннотации, а не по пустому `workflow_run_id` пропущенной карточки.

## Что произошло в 133 запусках по расписанию

| Взаимоисключающий итог | Quote | Quiz |
|---|---:|---:|
| `published_verified` · проверенная запись и результат отправки | 12 | 5 |
| `not_open` · ещё до начала окна | 29 | 0 |
| `already_verified` · дневной слот уже закрыт | 29 | 0 |
| `not_due` · ещё нет следующего задания, без пропуска | 0 | 25 |
| `expired_before_dispatch` · записан пропуск без отправки | 0 | 2 |
| `writer_skipped` · проверка допуска завершена, writer не запускался | 6 | 14 |
| `ci_gate_failed` · остановка на шаге проверки CI | 6 | 4 |
| `main_gate_failed` · остановка на шаге проверки текущего main | 0 | 1 |
| **Всего** | **82** | **51** |

122 зелёных запуска, но только 17 подтверждённых отправок. Не приписывать `writer_skipped` причину по одной аннотации об остатке. Среди 11 отказов до шага отправки только три пересекли плановые окна своих очередей: Quote 05.12 и дважды 08.12. Обе даты закрыты **другими** запусками. Например, 08.12 последовали отказы в проверке CI у 48053388129 и 48086167771, затем 48109124807 опубликовал #1647. В этот же день у Quiz нет планового окна. Отказ шага проверки не устанавливает причину отказа и не доказывает ошибку Telegram.

Остальные семь запусков не относятся к расписанию: две ручные валидации Quiz, две ручные перепривязки Quote, одна отмена без jobs и два неуспешных `push` без jobs на `agent/vcm-quote-admission`. Для последних трёх `no_jobs` означает отсутствие job в API, а не вывод о состоянии провайдера.

## Где прошло время

Только для 17 подтверждённых публикаций: медиана от создания запуска до записи времени публикации — **37,4 с**, 14 из 17 уложились в минуту. От старта job, выполняющего отправку, до публикации прошло 20,2–37,5 с. Два больших разрыва видны ещё до его старта: Quote 08.12 — 16:41:46 → 17:08:34 (26:48), Quiz 07.12 — 12:10:46 → 12:31:49 (21:03). Это не время вызова Telegram и не доказательство ожидания конкретной блокировки. Исключать задержки в других случаях по этой успешной выборке нельзя.

**Практический вывод:** следить за отсутствием запуска в открытом окне отдельно от остановок на проверке CI и от отсутствия подтверждения после намерения. Повтор внутри отправителя не исправит окно, в котором отправитель вообще не стартовал. Внешний наблюдатель не устанавливался. Не менять дедлайны, не обходить CI и не повторять старые отправки по этой выписке.

## Границы и воспроизведение

1. GitHub Actions API: `actions/workflows/{id}/runs?created=2026-12-01T00:00:00Z..2026-12-14T04:50:00Z&per_page=100` без фильтра результата. Quote `408915962` №53–139, Quiz `436263350` №3–55. Число строк равно `total_count` для каждого ответа; номера непрерывны, попытка везде 1. Предшествующие №52 и №2 завершены 30.11. Проверены `actions/runs/{run_id}/jobs` и `check-runs/{job_id}/annotations` для выполненных jobs по расписанию. Сырые логи, тексты постов и аннотаций не сохраняются в CSV.
2. `created` и `started` — `created_at` и `run_started_at` GitHub, не время cron; `last_job_end` — максимум `completed_at` не пропущенных jobs. Проверено пересечение с запасом: `created < конец` и `last_job_end >= начало`, даже если запуск начался раньше открытия. Это верхняя оценка присутствия запуска, не времени работы отправителя. Фактический cron конкретного запуска не установлен. По видимым данным нельзя различить задержку, отсутствие события и утрату записи.
3. `admission_job` и `writer_job` — ID jobs, не доказательство взятия блокировки. `send_step` — заключение шага `Send exactly…`, пусто при отсутствии шага. `prepared` — время подготовки из dispatch, совпавшее с `attempted_at_utc` ledger, **не** метка сетевого вызова. `published` — `published_at_utc` ledger. Для `published_verified` сверены run/attempt, SHA, ID карточки, intent, хеш нагрузки, цель `-1001295216957`, `target-proof`, `provider_effect=verified`, номер и URL сообщения. У Quote номер взят из outcome с проверкой `queue_digest` против соответствующего dispatch; у Quiz — из вложенного `receipt`. Это исторические подтверждения, не новый запрос видимости. У пропусков вместо результата стоит `skip_commit`.
4. Для сверки `outcome_blob` на указанном снимке использовать `git rev-parse <SHA>:content/telegram/lordchrist/<путь>/<run_id>-1/outcome.json`, где путь — `dispatches/v6` или `quiz-series-dispatches`. Соседние файлы — `dispatch.json`, `target-proof.json`. Журналы — `quote-v6-publication-ledger.json` и `quiz/lordchrist-quiz-series-04-ledger.json`. Отдельный `claim.json` есть только у двух отправок 13.12 в этой выборке. Отсутствие результата само по себе не означает неудачу или право повтора.
5. SHA-256 CSV (ASCII, LF) `2ed903d48acdc18ccd19330854755ad5c10967204491d6fd096da6de761e6752`. `python -m pytest tests/test_lordchrist_delivery_december.py` проверяет целостность и пересчитывает окна без сети. Тест не заменяет независимую сверку GitHub и состояния. CSV не загружается планировщиком.
