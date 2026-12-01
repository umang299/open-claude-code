"""PowerShell's CLIXML error output is turned back into plain text (no XML reaches the model)."""

from __future__ import annotations

from occ.tools.shell import _clixml_to_text

PARSE_ERROR_CLIXML = (
    "#< CLIXML\r\n"
    '<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">'
    '<S S="Error">At line:4 char:18_x000D__x000A_</S>'
    '<S S="Error">The token &apos;&amp;&amp;&apos; is not a valid statement separator.'
    "_x000D__x000A_</S>"
    '<S S="Error">    + CategoryInfo          : ParserError: (:) [], '
    "ParentContainsErrorRecordException_x000D__x000A_</S>"
    "</Objs>"
)


def test_clixml_error_becomes_plain_text_without_xml() -> None:
    text = _clixml_to_text(PARSE_ERROR_CLIXML)

    assert "<Objs" not in text
    assert "_x000D_" not in text
    assert "The token '&&' is not a valid statement separator." in text
    assert "At line:4 char:18" in text


def test_plain_output_is_returned_unchanged() -> None:
    assert _clixml_to_text("hello\nworld") == "hello\nworld"
