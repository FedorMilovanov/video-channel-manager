import pytest
from video_channel_manager.platforms.youtube.tlp_localization_source import require_tlp_source_preservation as check


@pytest.mark.parametrize(
    "kind,url,retained",
    [
        ("truncated_registered_duplicate", "https://rutube.ru/chan", "https://rutube.ru/channel/74579453/"),
        (
            "truncated_registered_duplicate",
            "https://www.youtube.com/playlist?list=PLy9lLJfoq3uZcrWY0F3Qux93xos6kIS7",
            "https://www.youtube.com/playlist?list=PLy9lLJfoq3uZcrWY0F3Qux93xos6kIS7-",
        ),
        ("incomplete_terminal_source", "https://www.yo", None),
    ],
)
def test_exact_url_evidence(kind, url, retained):
    before = (
        ("Text " + retained + "\nDuplicate " + url)
        if retained
        else "Text\nAdditional references:\n- Research source: " + url
    )
    after = ("Text " + retained) if retained else "Text"
    primary = retained or "Russian text"
    evidence = [dict(video_id="a1234567890", url=url, kind=kind, retained_url=retained)]
    kwargs = dict(video_id="a1234567890", primary=primary, before=before, after=after, evidence=evidence)
    check(**kwargs)
    cases = [
        dict(evidence=[]),
        dict(evidence=evidence + evidence),
        dict(video_id="b1234567890"),
        dict(primary=primary + " " + url),
        dict(after=after + " https://example.invalid/x"),
        dict(before=before + "\n" + url),
    ]
    if retained:
        cases += [
            dict(primary="Russian text"),
            dict(after="Text"),
            dict(evidence=[{**evidence[0], "retained_url": "https://example.invalid/x"}]),
        ]
    else:
        cases += [dict(before="Text " + url), dict(before=before + "\nUnrelated text")]
    for case in cases:
        with pytest.raises(ValueError):
            check(**{**kwargs, **case})


@pytest.mark.parametrize("line", ["Original: named translator", "0:00 Intro", "https://example.invalid/source"])
def test_other_links_and_credits_remain_protected(line):
    retained = "https://rutube.ru/channel/74579453/"
    url = "https://rutube.ru/chan"
    before = f"Original: named translator\n0:00 Intro\nText {retained}\nhttps://example.invalid/source\n{url}"
    evidence = [dict(video_id="a1234567890", url=url, kind="truncated_registered_duplicate", retained_url=retained)]
    after = before.rsplit("\n", 1)[0]
    kw = dict(video_id="a1234567890", primary=retained, before=before, after=after, evidence=evidence)
    check(**kw)
    altered = "\n".join(s for s in after.splitlines() if s != line)
    assert altered != after and line not in altered
    with pytest.raises(ValueError):
        check(**{**kw, "after": altered})
