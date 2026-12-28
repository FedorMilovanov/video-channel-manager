# 5 корневых упущений в последнем UPDATE очереди постов (PR #1240 / #1220)

Объект анализа: PR #1240 `fix(quotes): move scheduled admission and CI wait outside shared writer`
(открыт, 2026-12-12) для очереди цитат @lordchrist, по шаблону merged PR #1220 `perf(quiz)…` (2026-12-09).
Оба патча выносят read-only `scheduled-admission` (решение «нужен ли writer» + ожидание CI) в отдельный
job с per-run concurrency-группой, вне блокировки `concurrency: group lordchrist-telegram-publisher, queue: max`.
Writer теперь держит лок только на сам send и вызывает quality-gate с `--wait-seconds 0`.

Вывод: патч убрал из критической секции только *ожидание CI*, но не устранил корень тормозов очереди.
Ниже 5 реальных корневых упущений (не поверхностные баги), из-за которых очередь продолжит «тупить».

---

## 1. Нет передачи результата admission → writer: весь пересчёт очереди/ledger/кросс-трека/префлайта повторяется ПОД локом

Admission считает:
`dispatch_release_and_queue()` + `load_ledger()` + `guard_cross_track()` + `strict_next_post()` +
`daily_slot_closed_reason()` + `validate_schedule()` — и из всего этого выводит **один бит** `requires_writer`.

Writer (`prepare()` в `scripts/lordchrist_quote_v6_publisher.py:339`) вызывает **то же самое заново**:
`dispatch_release_and_queue()` + `load_ledger()` + `guard_cross_track()` + `strict_next_post()` +
`daily_slot_closed_reason()` + `require_quote_only()` + `require_semantic_approval()` +
`validate_schedule()` + `target_from_provider()` (сетевой preflight к Telegram API) + `prepare_next()`;
затем `send()` (файл, строка с `def send`) снова `dispatch_release_and_queue()` + `load_ledger()` +
`verify_persisted_intent()` + `guard_cross_track()` + `make_rendered()`.

Корень: оптимизация убрала из критической секции только *wait на CI*. Доминирующая длительность лока —
prepare + intent-persist (git push в `state/lordchrist-telegram`) + final quality-gate + send +
outcome-persist (ещё один git push) — **не изменилась**. И тяжёлый compute (rebuild очереди + валидация
ledger с побайтовым сравнением payload SHA по всем постам) теперь выполняется дважды на каждый пост.
Любой конкурентный прогон (ручной publish, отправка кворца, writer следующего тика) по-прежнему ждёт
полную длительность пайплайна за локом `queue: max`. Очередь продолжает сериализоваться на вычислениях,
которые уже один раз сделала.

---

## 2. Спекулятивный захват лока / TOCTOU: `requires_writer` — это 1-битный снимок момента, который не покрывает реальные гейты writer

Admission **никогда** не вызывает `require_quote_only()`, `require_semantic_approval()`,
`target_from_provider()` и не проходит `prepare_next()` с его проверками `manual_canary` + дневного бюджета.
Эти гейты в `prepare()` могут вернуть no-op (`editorial_hold`, протухший target-proof, отсутствует
ручной canary) **уже после** захвата лока.

Между тем как admission закончился и writer реально стартовал, конкурентный ручной publish/кворц-отправка
может перевернуть ledger так, что утренний слот уже закрыт → writer срабатывает вхолостую. 1-битное
решение не может выразить ни одну из этих ситуаций, поэтому лок захватывается (и `queue: max`
сериализует остальных) ради no-op.

Корень: read-only admission-решение **не является** мутационным гейтом, но дизайн доверяет ему решать,
брать ли лок. Эффект: другие прогоны блокируются за writer-ом, который уже «съел» 420 c ожидания CI в
admission и ничего не отправил.

---

## 3. Каждый из 6–7 дневных cron-тиков платит полную стоимость admission ещё до ответа `requires_writer=false`

`dispatch_release_and_queue()` (publisher:171) пересобирает v6-очередь из защищённого digest (грузит и
валидирует ledger-JSON, реконструирует editorial-очереди); `load_ledger()` (telegram_state.py) заново
валидирует весь ledger (digest + per-post payload SHA по всем entry); `guard_cross_track()` (publisher:184)
прогоняет channel-wide кросс-трек-барьер — **всё это до того**, как скрипт доходит до `strict_next_post()`.

В день-no-op (очередь пуста, слот уже опубликован, час < 10 МСК) admission всё равно делает всё перечисленное.
Гейт, который должен *избегать* работы writer-а, сам выполняет ту же тяжёлую работу **перед** принятием
решения. Корень: admission отсекается **после** дорогой оценки, а не до неё. Оптимизация снизила
конкуренцию за лок, но время принятия решения каждым тиком по-прежнему определяется rebuild-ом, а не
ожиданием CI, — и каждый тик жжёт runner-минуты.

---

## 4. Сплит «CI-wait 420с + повторная проверка `--wait-seconds 0`» хрупок и может тихо пропустить отправку

Admission ждёт до `SCHEDULED_QUALITY_WAIT_SECONDS = 420.0` (`telegram_github_quality_gate.py:13`) green
`ci.yml` для запиненного SHA, потом выдаёт `requires_writer=true`. Writer вызывает **тот же** гейт с
`--wait-seconds 0` (мгновенно).

Гонка: если green-run admission-а флейкнулся/был перекрыт, или статус CI переключился между окончанием
admission и мгновенной проверкой writer (writer стартует только после `needs: scheduled-admission`, GitHub
может отложить его на секунды–минуты; за это время может прилететь новый push → `require_current_main_ref`
падает → гейт бросает исключение → writer no-op), 420 c инвестиций выбрасываются и утренняя цитата
**тихо не улетает**. `select_successful_quality_run()` принимает только `event in {"push","workflow_dispatch"}`
(quality_gate:36) — если единственный green-run для SHA был триггернут иначе, гейт тоже не найдёт его.

Корень: результат гейта не передаётся сквозь пайплайн, а пересчитывается мгновенно и может разойтись с
admission. В день с загруженным CI это выглядит как «очередь затупила / пропустила слот».

---

## 5. Гейт-логика writer-а продублирована в двух местах и неизбежно разойдётся (drift)

Admission inline в workflow считает «есть ли работа» через
`daily_slot_closed_reason(mode="scheduled", scheduled_slot="morning")` + `hour < 10` + `validate_schedule()`
— и **не соответствует** реальному гейту `prepare()`: тот ещё требует `require_quote_only()`,
`require_semantic_approval()`, `target_from_provider()` и `prepare_next()` с `manual_canary`/бюджетом.

Две копии одного решения, поддерживаемые вручную в heredoc `run:`. Любое изменение гейта в `prepare()`
(новый hold, новая предусловие) надо вручную зеркалить в admission, иначе решение о локе становится
неправильным: admission говорит `requires_writer=true` (слот открыт), а `prepare()` возвращает
`editorial_hold` → writer берёт лок и ничего не шлёт; или admission недосчитывает из-за незнания про
`manual_canary`.

Корень: admission-предикат — это устаревшая, частичная реимплементация гейта `prepare()`. Это
maintenance/корневое упущение, которое гарантирует будущие регрессии, когда очередь «просыпается»
(берёт лок), но ничего не делает, либо пропускает, когда должна сработать.

---

## Что реально устранило бы корень (набросок, не патч)

- Передавать из admission не бит, а **готовый, подписанный результат гейта** (тот же `prepare()` в
  read-only режиме, без provider-write), и в writer-е переиспользовать его, а не пересчитывать.
- Сузить критическую секцию до **только** атомарного state-push + send; prepare/semantic/preflight
  вынести ДО захвата лока (admission уже это делает — распространить на writer).
- Заменить per-run admission-лок на **дедупликацию по (digest, slot, date)**, чтобы no-op тики не тратили
  тяжёлый rebuild и не конкурировали за runner.
- Передавать **доказательство CI** (run_id) сквозь пайплайн вместо мгновенной повторной проверки.
- Свести гейт к **одной** функции, вызываемой и из admission, и из writer (устранить дубликат).
