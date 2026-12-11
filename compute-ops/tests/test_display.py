from pathlib import Path
import sys
from urllib.parse import unquote, urlsplit

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import display


def test_table_has_stable_columns_and_unknown_values():
    assert display.table(["Job", "State"], [["7", None]]) == (
        "| Job | State |\n| --- | --- |\n| 7 | Unknown |\n"
    )


def test_table_escapes_native_text_and_keeps_safe_links():
    result = display.table(["Run"], [["a|b\n[x](javascript:1)<b>"],
                                    [("report|1", "notes/a b.md#result")]])
    assert "a\\|b" in result and "&lt;b&gt;" in result
    assert "\\[x\\]" in result and result.count("\n") == 4
    assert "[report\\|1](notes/a%20b.md%23result)" in result


@pytest.mark.parametrize("prefix", ["", "notes/", "/reports/"])
@pytest.mark.parametrize("filename", ["report#2.md", "report?2.md", "report%20final.md", "report[2]%20?#.md"])
def test_local_link_destinations_decode_to_the_exact_filesystem_path(prefix, filename):
    reference = prefix + filename
    result = display.table(["Report"], [[("report", reference)]])
    href = result.split("[report](", 1)[1].split(")", 1)[0]
    parsed = urlsplit(href)
    assert not parsed.scheme and not parsed.netloc
    assert not parsed.query and not parsed.fragment
    assert unquote(parsed.path) == reference


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_http_links_preserve_query_fragment_and_percent_encoding(scheme):
    reference = f"{scheme}://example.test/report%20final.md?case=2&label=a%20b#result"
    result = display.table(["Report"], [[("report", reference)]])
    href = result.split("[report](", 1)[1].split(")", 1)[0]
    assert href == reference
    parsed = urlsplit(href)
    assert parsed.path == "/report%20final.md"
    assert parsed.query == "case=2&label=a%20b"
    assert parsed.fragment == "result"


@pytest.mark.parametrize("scheme", ["http", "https"])
@pytest.mark.parametrize("authority,host,port", [
    ("[::1]", "::1", None), ("[2001:db8::1]:8443", "2001:db8::1", 8443),
])
def test_http_ipv6_links_preserve_authority_and_url_components(scheme, authority, host, port):
    reference = f"{scheme}://{authority}/report%20final.md?case=2&label=a%20b#result"
    result = display.table(["Report"], [[("report", reference)]])
    href = result.split("[report](", 1)[1].split(")", 1)[0]
    assert href == reference
    parsed = urlsplit(href)
    assert parsed.hostname == host and parsed.port == port
    assert parsed.path == "/report%20final.md"
    assert parsed.query == "case=2&label=a%20b" and parsed.fragment == "result"


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_http_ipv6_links_keep_markdown_delimiters_encoded(scheme):
    reference = f'{scheme}://[::1]/report)[extra](javascript:alert(1))?q=<b>|\\#"result"'
    result = display.table(["Report"], [[("report", reference)]])
    href = result.split("[report](", 1)[1].split(")", 1)[0]
    assert href.startswith(f"{scheme}://[::1]/")
    assert unquote(href) == reference
    assert not any(character in href for character in '()|<>\\" ')
    assert result.count("](") == 1 and result.count("\n") == 3


@pytest.mark.parametrize("ref", ["javascript:alert(1)", "data:text/html,bad", "//bad.example/x"])
def test_unsafe_link_schemes_remain_literal(ref):
    result = display.table(["Report"], [[("report", ref)]])
    assert "](javascript:" not in result and "](data:" not in result and "](//" not in result
    assert "report" in result


@pytest.mark.parametrize(("reference", "literal"), [
    ("//[", r"//\["),
    ("https://[", r"https://\["),
    ("https://[not-an-ip]/a|b", r"https://\[not-an-ip\]/a\|b"),
    ("http://[127.0.0.1]/report", r"http://\[127.0.0.1\]/report"),
])
def test_malformed_url_authorities_remain_escaped_literal(reference, literal):
    assert display.table(["Report"], [[("report|1", reference)], ["next"]]) == (
        "| Report |\n| --- |\n"
        f"| report\\|1 ({literal}) |\n| next |\n"
    )


def test_tildes_remain_literal_in_headers_cells_and_link_labels():
    rows = [["~~FAILED~~"], [("~~report~~", "notes/a~b.md")]]
    assert display.table(["~~State~~"], rows) == (
        "| \\~\\~State\\~\\~ |\n| --- |\n"
        "| \\~\\~FAILED\\~\\~ |\n"
        "| [\\~\\~report\\~\\~](notes/a~b.md) |\n"
    )


def test_table_accepts_4097_character_cell_within_output_limit():
    value = "x" * 4097
    assert display.table(["a"], [[value]]) == f"| a |\n| --- |\n| {value} |\n"


def test_table_accepts_thirteen_headers_within_output_limit():
    headers = [f"h{i}" for i in range(13)]
    assert display.table(iter(headers), [["x"] * 13]) == (
        "| " + " | ".join(headers) + " |\n"
        "| " + " | ".join(["---"] * 13) + " |\n"
        "| " + " | ".join(["x"] * 13) + " |\n"
    )


def test_table_rejects_shape_and_size_instead_of_truncating():
    with pytest.raises(ValueError):
        display.table(["a"], [[1, 2]])
    with pytest.raises(ValueError):
        display.table(["a"], [[1]] * 257)
    with pytest.raises(ValueError):
        display.table(["a"], [["x" * 1024]] * 256)


def test_table_stops_reading_after_its_row_limit():
    def rows():
        for _ in range(257):
            yield ["x"]
        raise AssertionError("read beyond the bounded prefix")
    with pytest.raises(ValueError):
        display.table(["a"], rows())


def test_table_accepts_256_rows():
    assert display.table(["a"], (["x"] for _ in range(256))) == (
        "| a |\n| --- |\n" + "| x |\n" * 256
    )


@pytest.mark.parametrize(("character", "encoded"), [
    ("x", "x"), ("\u00e9", "\u00e9"), ("~", r"\~"), ("&", "&amp;"),
])
@pytest.mark.parametrize("position", ["header", "cell", "link_label"])
def test_table_accepts_exact_utf8_limit_and_rejects_one_byte_more(character, encoded, position):
    def render(value):
        if position == "header":
            return display.table([value], [])
        if position == "link_label":
            return display.table(["a"], [[(value, "report.md")]])
        return display.table(["a"], [[value]])

    available = display.MAX_BYTES - len(render("").encode("utf-8"))
    count, padding = divmod(available, len(encoded.encode("utf-8")))
    value = character * count + "x" * padding
    result = render(value)
    assert len(result.encode("utf-8")) == 65536
    assert encoded * count + "x" * padding in result
    with pytest.raises(ValueError, match="output limit"):
        render(value + "x")


@pytest.mark.parametrize(("prefix", "character", "encoded"), [
    ("notes/", "x", "x"),
    ("https://[::1]/", "x", "x"),
    ("notes/", "\u00e9", "%C3%A9"),
    ("notes/", "%", "%25"),
    ("notes/", "?", "%3F"),
    ("notes/", "#", "%23"),
    ("//[", "~", r"\~"),
])
def test_link_references_share_the_utf8_output_budget(prefix, character, encoded):
    def render(value):
        return display.table(["a"], [[("report", prefix + value)]])

    available = display.MAX_BYTES - len(render("").encode("utf-8"))
    count, padding = divmod(available, len(encoded))
    value = character * count + "x" * padding
    result = render(value)
    assert len(result.encode("utf-8")) == 65536
    assert encoded * count + "x" * padding in result
    with pytest.raises(ValueError, match="output limit"):
        render(value + "x")


def test_header_consumption_is_bounded_by_minimum_encoded_table_size():
    # Each empty column needs 3 header bytes and 6 separator bytes, plus 4 per table.
    columns = (display.MAX_BYTES - 4) // 9
    result = display.table(("" for _ in range(columns)), [])
    assert len(result.encode("utf-8")) == 9 * columns + 4

    consumed = []

    def headers():
        for _ in range(columns + 1):
            consumed.append(1)
            yield ""
        raise AssertionError("read past the output-derived header limit")

    with pytest.raises(ValueError, match="output limit"):
        display.table(headers(), [])
    assert len(consumed) == columns + 1


def test_table_stops_consuming_headers_when_the_output_budget_is_exhausted():
    def headers():
        yield "x" * display.MAX_BYTES
        raise AssertionError("read headers after the output limit was exceeded")

    with pytest.raises(ValueError, match="output limit"):
        display.table(headers(), [])


def test_table_stops_consuming_rows_when_the_output_budget_is_exhausted():
    def rows():
        yield ["x" * display.MAX_BYTES]
        raise AssertionError("read rows after the output limit was exceeded")

    with pytest.raises(ValueError, match="output limit"):
        display.table(["a"], rows())


@pytest.mark.parametrize("position", ["header", "cell"])
def test_table_checks_encoded_budget_before_rendering_later_values(position):
    # The fourth value exceeds 64 KiB after HTML escaping; the invalid tail is unread.
    values = ["&" * 4096] * 4 + [object()]
    with pytest.raises(ValueError, match="output limit"):
        if position == "header":
            display.table(values, [])
        else:
            display.table(["a"] * len(values), [values])


def test_eta_is_unknown_or_explicitly_conditional():
    assert display.eta_text(None) == "Unknown"
    value = display.eta_text({"after_start_seconds": 1800, "basis": "prior run"})
    assert "30 min after start" in value and "prior run" in value


@pytest.mark.parametrize(("seconds", "duration"), [
    (31536001, "31536001 s"),
    (31536060, "525601 min"),
])
def test_eta_accepts_positive_runtime_longer_than_one_year(seconds, duration):
    assert display.eta_text({"after_start_seconds": seconds, "basis": "prior run"}) == (
        f"{duration} after start (prior run)"
    )


def test_eta_converts_an_aware_range_without_using_walltime():
    value = display.eta_text({"finish_at": "2026-12-10T22:00:00Z",
                              "finish_by": "2026-12-10T22:30:00Z", "basis": "throughput"},
                             "America/Chicago")
    assert "2026-12-10 16:00 CST" in value and "16:30 CST" in value
    assert "throughput" in value


@pytest.mark.parametrize("value", [
    {"finish_at": "2026-12-10T22:00:00", "basis": "bad"},
    {"after_start_seconds": True, "basis": "bad"},
    {"after_start_seconds": 0, "basis": "bad"},
    {"after_start_seconds": 1, "finish_at": "2026-12-10T22:00:00Z", "basis": "bad"},
    {"finish_at": "2026-12-10T22:00:00Z", "finish_by": "2026-12-10T21:00:00Z", "basis": "bad"},
    {"finish_at": "2026-12-10T22:00:00Z"},
    {"walltime": 1800, "basis": "bad"},
])
def test_eta_rejects_unjustified_or_ambiguous_estimates(value):
    with pytest.raises(ValueError):
        display.eta_text(value)


def test_timestamp_requires_timezone_and_valid_target_zone():
    assert display.timestamp("2026-12-10T22:00:00Z", "UTC").endswith("UTC")
    with pytest.raises(ValueError):
        display.timestamp("2026-12-10T22:00:00")
    with pytest.raises(ValueError):
        display.timestamp("2026-12-10T22:00:00Z", "Not/AZone")
