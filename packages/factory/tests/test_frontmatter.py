from __future__ import annotations

import pytest

from multiagent_factory.frontmatter import FrontmatterError, parse


def doc(*lines: str) -> str:
    return "\n".join(["---", *lines, "---", "body text", ""])


def test_scalars_and_body() -> None:
    result = parse(
        doc(
            "name: demo",
            "count: 3",
            "ratio: 0.5",
            "neg: -2",
            "on: true",
            "off: false",
            "nothing: null",
            "tilde: ~",
        )
    )
    assert result.meta == {
        "name": "demo",
        "count": 3,
        "ratio": 0.5,
        "neg": -2,
        "on": True,
        "off": False,
        "nothing": None,
        "tilde": None,
    }
    assert result.body == "body text\n"


def test_quoted_strings_and_escapes() -> None:
    result = parse(
        doc(
            'a: "hello: world"',
            "b: 'it''s'",
            r'c: "tab\there \"q\""',
            "d: '  padded  '",
            'e: "123"',
        )
    )
    assert result.meta["a"] == "hello: world"
    assert result.meta["b"] == "it's"
    assert result.meta["c"] == 'tab\there "q"'
    assert result.meta["d"] == "  padded  "
    assert result.meta["e"] == "123"


def test_colon_inside_plain_value_and_comment_stripping() -> None:
    result = parse(
        doc("description: Use when: something happens  # trailing comment", "url: http://x.test/a")
    )
    assert result.meta["description"] == "Use when: something happens"
    assert result.meta["url"] == "http://x.test/a"


def test_block_list_and_inline_list() -> None:
    result = parse(doc("skills:", "  - a", "  - b", "tags: [x, 'y z', 3]", "empty: []"))
    assert result.meta["skills"] == ["a", "b"]
    assert result.meta["tags"] == ["x", "y z", 3]
    assert result.meta["empty"] == []


def test_list_at_same_indent_as_key() -> None:
    result = parse(doc("skills:", "- a", "- b", "next: 1"))
    assert result.meta == {"skills": ["a", "b"], "next": 1}


def test_list_of_maps() -> None:
    result = parse(
        doc(
            "labels:",
            "  - value: good",
            "    description: A good one",
            "    score: 1",
            "  - value: bad",
            "    score: 0",
            "passing_score: 1",
        )
    )
    assert result.meta["labels"] == [
        {"value": "good", "description": "A good one", "score": 1},
        {"value": "bad", "score": 0},
    ]
    assert result.meta["passing_score"] == 1


def test_nested_mapping() -> None:
    result = parse(doc("outer:", "  inner: 1", "  deeper:", "    x: y", "after: z"))
    assert result.meta == {"outer": {"inner": 1, "deeper": {"x": "y"}}, "after": "z"}


def test_comments_and_blank_lines_are_ignored() -> None:
    result = parse(doc("# a comment", "", "a: 1", "  ", "# another", "b: 2"))
    assert result.meta == {"a": 1, "b": 2}


def test_crlf_and_bom() -> None:
    text = "\ufeff---\r\nname: x\r\nitems:\r\n  - 1\r\n---\r\nBody\r\n"
    result = parse(text)
    assert result.meta == {"name": "x", "items": [1]}
    assert result.body == "Body\n"


def test_empty_frontmatter_gives_empty_mapping() -> None:
    result = parse("---\n---\nbody\n")
    assert result.meta == {}
    assert result.body == "body\n"


def test_empty_value_is_null() -> None:
    assert parse(doc("a:", "b: 1")).meta == {"a": None, "b": 1}


def test_body_may_contain_fences() -> None:
    result = parse("---\na: 1\n---\nfirst\n---\nsecond\n")
    assert result.meta == {"a": 1}
    assert result.body == "first\n---\nsecond\n"


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("no fence at all\n", "must start with"),
        ("---\na: 1\nno closing fence\n", "not closed"),
        (doc("a: 1", "a: 2"), "duplicate key 'a'"),
        (doc("a:\tvalue"), "expected 'key: value'"),
        (doc("\tb: 1"), "tabs"),
        (doc("a: |", "  block"), "block scalars"),
        (doc("a: >"), "block scalars"),
        (doc("a: &anchor x"), "unsupported YAML"),
        (doc("a: {x: 1}"), "inline mappings"),
        (doc("a: [1, 2"), "not closed"),
        (doc("a: [1,, 2]"), "empty element"),
        (doc("a: [[1]]"), "nested inline lists"),
        (doc('a: "unterminated'), "unterminated"),
        (doc('a: "ok" junk'), "unexpected text"),
        (doc(r'a: "bad \q escape"'), "unsupported escape"),
        (doc("a: 1", "  b: 2"), "unexpected indentation"),
        (doc("- a", "- b"), "must be a mapping"),
        (doc("justtext"), "expected 'key: value'"),
        (doc("a:b"), "expected 'key: value'"),
    ],
)
def test_malformed_frontmatter_is_rejected_with_a_line_number(text: str, fragment: str) -> None:
    with pytest.raises(FrontmatterError) as info:
        parse(text)
    assert fragment in str(info.value)
    assert info.value.line is not None


def test_error_reports_the_file_line() -> None:
    with pytest.raises(FrontmatterError) as info:
        parse(doc("ok: 1", "also: fine", "bad line"))
    assert info.value.line == 4
