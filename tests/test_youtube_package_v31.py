"""Owner's v3.1 is a new manual package, never retroactive live copy enforcement."""

from __future__ import annotations

from video_channel_manager.youtube_package_v31 import validate_five_block_package

YESENIN = "https://www.youtube.com/playlist?list=PLy9lLJfoq3uapKkid7HzfXHmSi3FR2y3Q"
SINGING = "https://www.youtube.com/playlist?list=PLy9lLJfoq3uaxXMvilfZIYVXsf4fY18T8"


def make_package() -> str:
    titles = "Есенин ⚡ СЕРДЦЕ ПРОДОЛЖАЕТ ПЕТЬ ⚡ Сергей Есенин\nПоэтический цикл ⚡ ЗНАКИ ВРЕМЕНИ ⚡ Сергей Есенин\nЕсенин: страницы жизни ⚡ СТИХИ СКВОЗЬ ГОДЫ\nТема природы ⚡ ОБРАЗ ЗИМЫ ⚡ Сергей Есенин\n«Открытая книга» ⚡ ПОЭЗИЯ И ВРЕМЯ ⚡ Сергей Есенин"
    social = "*VK:* https://vk.ru/thelegendarypoet\n*Телеграм:* https://t.me/thelegendarypoet\n*Рутуб:* https://rutube.ru/channel/74579453/\n*Сайт:* https://thelegendarypoet.ru/"
    paragraphs = []
    for i in range(6):
        seed = f"Литературный абзац {i + 1}. Образы и композиция могут обсуждаться отдельно от фактов. "
        body = (seed * 8)[:525].rstrip()
        emph = [
            "",
            " *Чтение текста.*",
            " _Образ автора._",
            " *Стихотворный ритм.*",
            " _Форма стиха._",
            " *Заключительный образ.*",
        ][i]
        paragraphs.append((body + emph)[:570])
    desc = (
        f"Плейлист «Сергей Есенин»: {YESENIN}\nПлейлист «Поющие Поэты»: {SINGING}\n\n"
        + social
        + "\n\n"
        + "\n\n".join(paragraphs)
        + "\n\n#Есенин #Поэзия #РусскаяКлассика #Литература #История #Культура #СтихиЕсенина #Автор #Чтение"
    )
    shorts = (
        "Поэтические образы Сергея Есенина и речь русского стиха в формате.\n\n"
        + "Год и редакция стихотворения устанавливаются по первичным источникам, а не по названию ролика."
        + " Проверяется дата первой публикации. Сведения о композиции отделяются от биографических фактов."
        + f"\n\n*Плейлист «Сергей Есенин»:* {YESENIN}\n*Плейлист «Поющие Поэты»:* {SINGING}\n\n"
        + "#СергейЕсенин #РусскаяПоэзия #Классика #Чтение"
    )
    pin = (
        "*«Поэтический цикл»* — Сергей Есенин, 1925\n\n"
        + "Этот закреп демонстрирует проверку структуры, а не готовый к публикации факт. " * 6
        + "\n_Строка оригинального стихотворения._\n_Другая точная строка._\n"
        + "Какой образ заметнее: природа или человеческая память?\n"
        + f"*Плейлист «Сергей Есенин»:* {YESENIN}\n*Плейлист «Поющие Поэты»:* {SINGING}"
    )
    tags = (
        "ТЕГИ: Есенин,Сергей Есенин,Русская Поэзия,Литература,Строка,Чтение,"
        "Культура,История,Природа,Рифма,Стихотворение,Классика,Лирика,Автор,Поэт,The Legendary Poet"
    )
    return "\n".join(f"```\n{block}\n```" for block in (titles, desc, shorts, pin, tags))


def test_valid_package_avoids_format_false_positive() -> None:
    pkg = make_package()
    errors = validate_five_block_package(pkg)
    assert not errors, [(error.block, error.code, error.message) for error in errors]


def test_shorts_reject_missing_or_extra_blank_lines() -> None:
    original = make_package()
    for before, after in (
        ("формате.\n\n", "формате.\n"),
        ("формате.\n\n", "формате.\n\n\n"),
        ("фактов.\n\n*Плейлист", "фактов.\n*Плейлист"),
        (f"{YESENIN}\n*Плейлист", f"{YESENIN}\n\n*Плейлист"),
        (f"{SINGING}\n\n#СергейЕсенин", f"{SINGING}\n#СергейЕсенин"),
    ):
        assert before in original
        candidate = original.replace(before, after, 1)
        assert any(
            issue.block == "shorts" and issue.code == "short_paragraph_spacing"
            for issue in validate_five_block_package(candidate)
        )


def test_shorts_reject_non_hashtag_tokens_in_final_block() -> None:
    original = make_package()
    hashtag_line = next(line for line in original.splitlines() if line.startswith("#") and len(line.split()) == 4)
    for suffix in (" extra", " #", " !", ","):
        candidate = original.replace(hashtag_line, hashtag_line + suffix, 1)
        assert any(
            issue.block == "shorts" and issue.code == "short_hashtags"
            for issue in validate_five_block_package(candidate)
        )


def test_detect_wrong_playlist_id_and_placeholder() -> None:
    pkg = make_package().replace("PLy9lLJfoq3uapKkid7HzfXHmSi3FR2y3Q", "PASTE-YESENIN-PLAYLIST-ID")
    issues = validate_five_block_package(pkg)
    assert "unknown_playlist" in {item.code for item in issues}
    assert "unresolved_marker" in {item.code for item in issues}


def test_detect_markdown_links_and_no_youtube_emphasis() -> None:
    pkg = (
        make_package()
        .replace("*VK:*", "**VK:**")
        .replace("https://vk.ru/thelegendarypoet", "[VK](https://vk.ru/thelegendarypoet)")
    )
    codes = {item.code for item in validate_five_block_package(pkg)}
    assert "markdown_link" in codes
    assert "social_order" in codes


def test_detect_bad_title_grammar_and_too_many_tags() -> None:
    pkg = make_package().replace("Есенин ⚡ СЕРДЦЕ", "Есенин⚡СЕРДЦЕ").replace("ТЕГИ: ", "ТЕГИ: неправильно, ")
    codes = {item.code for item in validate_five_block_package(pkg)}
    assert "lightning_spaces" in codes
    assert "tag_count_or_space" in codes


def test_owner_approved_borodino_title_and_separator_limit() -> None:
    original = make_package()
    first = original.splitlines()[1]
    approved = "Бородино ⚡ НЕДАРОМ ПОМНИТ ВСЯ РОССИЯ ⚡ Лермонтов — Киноверсия"
    candidate = original.replace(first, approved, 1)
    assert not validate_five_block_package(candidate)
    invalid = candidate.replace(" — Киноверсия", " ⚡ Киноверсия", 1)
    assert any(issue.code == "lightning_count" for issue in validate_five_block_package(invalid))


def test_new_format_is_not_inferred_from_legacy_description() -> None:
    assert [x.code for x in validate_five_block_package("Старое описание без пяти блоков.")] == ["five_blocks"]


def test_crlf_transport_is_supported() -> None:
    pkg = make_package().replace("\n", "\r\n")
    assert not validate_five_block_package(pkg)


def test_foreign_admin_link_fails_closed() -> None:
    pkg = make_package().replace(
        "https://thelegendarypoet.ru/", "https://cabinet.vkvideo.ru/dashboard/@thelegendarypoet"
    )
    assert "foreign_or_admin_url" in {item.code for item in validate_five_block_package(pkg)}


def test_description_rejects_wrong_soclink_order_and_too_few_paragraphs() -> None:
    pkg = make_package().replace("*VK:* https://vk.ru/thelegendarypoet", "*VK:* https://vk.com/thelegendarypoet")
    pkg = pkg.replace("Литературный абзац 6.", "Литературный абзац 5.")
    assert "social_order" in {item.code for item in validate_five_block_package(pkg)}


def test_short_link_with_underscore_does_not_count_as_italic() -> None:
    pkg = make_package().replace("PLy9lLJfoq3uapKkid7HzfXHmSi3FR2y3Q", "PLy9lLJfoq3uYTrhcN1TDMUeks46Y-TT_M")
    assert "short_format" not in {item.code for item in validate_five_block_package(pkg)}


def test_missing_social_and_invalid_pin_are_rejected() -> None:
    pkg = make_package().replace("*Сайт:* https://thelegendarypoet.ru/", "*Сайт:* ")
    pkg = pkg.replace("*«Поэтический цикл»*", "«Поэтический цикл»")
    codes = {item.code for item in validate_five_block_package(pkg)}
    assert "social_order" in codes
    assert "pin_header" in codes


def test_new_package_rejects_punctuation_that_breaks_public_bold_and_italic() -> None:
    original = make_package()
    for source, broken in (
        ("*Чтение текста.*", "*Чтение текста*."),
        ("*Стихотворный ритм.*", "*Стихотворный ритм*,"),
        ("_Образ автора._", "_Образ автора_:"),
        ("_Форма стиха._", "_Форма стиха_!"),
    ):
        assert source in original
        issues = validate_five_block_package(original.replace(source, broken))
        assert any(issue.block == "description" and issue.code == "emphasis_public_render" for issue in issues)


def test_pin_and_safe_external_dashes_do_not_confuse_public_emphasis_gate() -> None:
    original = make_package()
    assert not validate_five_block_package(original)
    assert "*«Поэтический цикл»* — Сергей Есенин" in original
    assert not any(issue.code == "emphasis_public_render" for issue in validate_five_block_package(original))
    broken = original.replace("_Строка оригинального стихотворения._", "_Строка оригинального стихотворения_.")
    assert any(
        issue.block == "pin" and issue.code == "emphasis_public_render" for issue in validate_five_block_package(broken)
    )


def test_no_facts_or_executors_in_copy_module() -> None:
    import inspect
    import video_channel_manager.youtube_package_v31 as module

    code = inspect.getsource(module)
    for forbidden in ("youtube_client", "update_video", "create_comment", "requests.post"):
        assert forbidden not in code


def test_registered_but_wrong_author_playlist_fails() -> None:
    """Whitelisted link does not imply the link belongs to the named poet."""
    pkg = make_package().replace(
        "Плейлист «Сергей Есенин»: " + YESENIN,
        "Плейлист «Сергей Есенин»: https://www.youtube.com/playlist?list=PLy9lLJfoq3ubOdGfY8orpQzGNAAvkqul5",
    )
    assert "author_playlist_mismatch" in {item.code for item in validate_five_block_package(pkg)}


def test_short_playlist_cannot_point_to_a_different_author() -> None:
    pkg = make_package()
    short = "*Плейлист «Сергей Есенин»:* " + YESENIN
    ix = pkg.index(short)
    candidate = pkg[:ix] + pkg[ix:].replace(
        short,
        "*Плейлист «Михаил Лермонтов»:* https://www.youtube.com/playlist?list=PLy9lLJfoq3ubOdGfY8orpQzGNAAvkqul5",
        1,
    )
    assert "short_playlist_mismatch" in {item.code for item in validate_five_block_package(candidate)}


def test_pinned_comment_must_end_with_same_two_playlists() -> None:
    pkg = make_package()
    line = "*Плейлист «Поющие Поэты»:* " + SINGING
    ix = pkg.rfind(line) + len(line)
    candidate = pkg[:ix] + "\nЛишний рекламный хвост." + pkg[ix:]
    assert "pin_playlist_position" in {item.code for item in validate_five_block_package(candidate)}


def test_author_registry_known_and_unsupported_names_are_rejected() -> None:
    pkg = make_package()
    candidate = pkg.replace(
        "Плейлист «Сергей Есенин»: " + YESENIN,
        "Плейлист «Несуществующий автор»: " + YESENIN,
    )
    assert "unknown_author" in {item.code for item in validate_five_block_package(candidate)}


def test_share_prefix_rejects_raw_markers_but_preserves_bold_comments() -> None:
    pkg = make_package()
    assert not validate_five_block_package(pkg)
    bad = pkg.replace("Плейлист «Сергей Есенин»: ", "*Плейлист «Сергей Есенин»:* ", 1)
    assert "share_prefix_markup" in {item.code for item in validate_five_block_package(bad)}
    bad_social = pkg.replace("*VK:* https://", "VK: https://", 1)
    assert "social_order" in {item.code for item in validate_five_block_package(bad_social)}
    assert "share_prefix_markup" not in {item.code for item in validate_five_block_package(bad_social)}
    bad_short = pkg.replace("Поэтические образы Сергея Есенина", "*Поэтические образы Сергея Есенина*", 1)
    assert any(
        item.block == "shorts" and item.code == "share_prefix_markup" for item in validate_five_block_package(bad_short)
    )


def test_playlist_labels_allow_bold_only_in_shorts_and_pin() -> None:
    pkg = make_package()
    codes = {item.code for item in validate_five_block_package(pkg)}
    assert "short_format" not in codes
    assert "short_playlist_mismatch" not in codes
    assert "pin_playlist_mismatch" not in codes


def test_long_form_pin_can_be_informative_but_not_unbounded() -> None:
    pkg = make_package()
    pin_start = pkg.index("*«Поэтический цикл»*")
    marker = "\n_Строка оригинального стихотворения._"
    ix = pkg.index(marker, pin_start)
    expanded = pkg[:ix] + " Проверенный содержательный контекст для полного закрепа." * 10 + pkg[ix:]
    assert not any(
        issue.block == "pin" and issue.code == "pin_length" for issue in validate_five_block_package(expanded)
    )
    oversized = pkg[:ix] + " Достоверный контекст." * 100 + pkg[ix:]
    assert "pin_length" in {issue.code for issue in validate_five_block_package(oversized) if issue.block == "pin"}
