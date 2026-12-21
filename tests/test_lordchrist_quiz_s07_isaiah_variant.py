from pathlib import Path

from video_channel_manager import lordchrist_quiz as quiz


def test_isaiah_s07_names_alexandrian_variant_without_claiming_all_lxx() -> None:
    path = Path(__file__).resolve().parents[1] / "content/telegram/lordchrist/quiz/lordchrist-quiz-series-07.json"
    series = quiz.load_quiz_series(path)
    item = next(item for item in series.items if item.publication_id == "lordchrist-quiz-s07-isaiah9-father-eternity")
    assert "Александрийскому кодексу" in item.question
    assert item.options[item.correct_option_index] == "«Отец будущего века»"
    assert "добавление Александрийского кодекса" in item.explanation
    assert "в основном тексте этого именования нет" in item.explanation
    assert item.scripture_references == ("Ис. 9:6–7",)


def test_held_quizzes_do_not_resolve_translation_ambiguities_as_facts() -> None:
    root = Path(__file__).resolve().parents[1] / "content/telegram/lordchrist/quiz"
    s06 = quiz.load_quiz_series(root / "lordchrist-quiz-series-06.json")
    anna = next(item for item in s06.items if item.publication_id == "lordchrist-quiz-s06-anna-84-years")
    assert "не уточняет это однозначно" in anna.explanation
    s07 = quiz.load_quiz_series(root / "lordchrist-quiz-series-07.json")
    hebrews = next(item for item in s07.items if item.publication_id == "lordchrist-quiz-s07-hebrews2-seed-abraham")
    assert hebrews.options[hebrews.correct_option_index] == "Семя Авраамово"
    assert "другие переводы" in hebrews.explanation


def test_historical_claims_stay_within_sources() -> None:
    root = Path(__file__).resolve().parents[1] / "content/telegram/lordchrist/quiz"
    s06 = quiz.load_quiz_series(root / "lordchrist-quiz-series-06.json")
    by_id = {item.publication_id: item for item in s06.items}
    assert "одно из возможных объяснений" in by_id["lordchrist-quiz-s06-matthew2-prophets-plural"].explanation
    assert "не доказательство происхождения" in by_id["lordchrist-quiz-s06-augustine-march25-dec25"].explanation
    s07 = quiz.load_quiz_series(root / "lordchrist-quiz-series-07.json")
    item = next(item for item in s07.items if item.publication_id == "lordchrist-quiz-s07-chrysostom-antioch-386")
    assert "в Антиохии" in item.options[item.correct_option_index]
