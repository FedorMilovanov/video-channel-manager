# Инертная VCM-пара: проверка, не загрузка

`queue.json` соответствует локальной модели `QuoteBatchQueue`; `review.json` — неподписанный черновик с `calendar: null` и всеми флагами допуска false. Файлы не импортированы, не активированы и не разрешают публикацию. Имеются HOLD_TRANSLATION, незакрытые права и независимая приёмка, вопрос ручной истории и качество отдельных переводов. A25 и другие рабочие переводы не считать утверждёнными.

Собрано локально адаптером `build-editorial-inert-candidate` из `../review-manifest.json`, `../additional-source-observations.json`, `../../W27-successor-intake.json` и read-only снимка predecessor ledger на state commit `3e968706f9015d4efa1ecdbba393f4ffeedf0228`. SHA-256 точных байтов ledger `sha256:1f56a340c08bd40baf934af6cde04f3a9778205b46435075f9cc521a5c667335`. Queue digest `sha256:f61c5e0e40892598603a20fcf68aeb747f1f0d9a752d7fef4ab4fc40f8e2b375`. Снимок — не доказательство текущего state и не является разрешением на запись.

Воспроизведение из корня репозитория: `python -m scripts.lordchrist_quote_successor build-editorial-inert-candidate --editorial content/research/lordchrist-golden-quotes-20261217/christmas-first-edition-review/review-manifest.json --observations content/research/lordchrist-golden-quotes-20261217/christmas-first-edition-review/additional-source-observations.json --w27 content/research/lordchrist-golden-quotes-20261217/W27-successor-intake.json --predecessor-ledger <путь-к-точным-байтам> --release-id lordchrist-quote-v7-christmas-review`. Результат только в stdout; команда не обращается к сети и не пишет state. Происхождение и актуальность всех входов должен проверить оператор отдельно. При любом изменении текстов, прав, календаря или predecessor нужны новые точные документы, хеши и соответствующая приёмка. Дальнейшая инициализация и отправка — отдельные защищённые операции после всех допусков и разрешений владельца.

## Повторная сверка и слоты

При повторной read-only проверке 19.12.2026 `origin/main` указывал на `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f`, state ref — на `3e968706f9015d4efa1ecdbba393f4ffeedf0228`. GitHub сообщил для ledger blob `770f5f0f40b1ffc86d3dc50b7af452ad04ebc661`, совпадающий с хешем локальных байтов; в них 30 `published/verified`. Это проверка GitHub state, не самостоятельная проверка Telegram и не гарантия актуальности после момента чтения. Перед дальнейшей операцией перечитать main и state.

Адаптер принимает дни с утренним и вечерним слотами и необязательной третьей карточкой в 15:00 МСК; другие времена, пропуски дней и перестановки отклоняются. Он проверяет структуру, но не может решить, раскрывает ли третья цитата отдельную мысль. При любом варианте формируемый `review.json` оставляет `calendar: null`: тестовая или предложенная раскладка не становится действующим расписанием.

## Выбранный календарь, ещё не включён

По поручению владельца выбраны 20–25 декабря 2026, ежедневно 10:00 и 20:00 МСК. `calendar-draft.json` структурно привязан к этому инертному queue digest и прошёл проверку модели, но не входит в активный review и не включает отправку. Если подключение не состоится до слота, не отправлять его задним числом и не делать автоматического догона. Реальный workflow на текущем main не содержит обработчика этого нового batch; локальный код ещё не внедрён.

## Уточнение смысловых рисков A50 и A52

В неподписанном review добавлены явные `HOLD_MEANING`: A50 обрывает контекст закона, A52 называет Христа только «Посредником и Поручителем». Review пересобран локальным адаптером на тех же проверенных байтах predecessor; исходные queue, текст, digest и все false-флаги не изменены. Сверка A50 и возможная полная граница: `../a17-a50-continuous-collation.md`.
