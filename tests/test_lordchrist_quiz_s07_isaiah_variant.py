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
