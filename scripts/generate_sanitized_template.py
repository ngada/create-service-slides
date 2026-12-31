"""Generate the 100% synthetic sanitized 32-slide Worship Template (`.pptx`)
and synthetic `.docx` sample Orders of Service for offline tests & golden evals.

Uses pure Python stdlib (`zipfile` + OpenXML) so it runs cleanly anywhere
without requiring external binaries or private church files.
"""

from __future__ import annotations

import html
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# 1. Synthetic 32-slide 4:3 Worship Template (.pptx) — ZERO real church data
# ---------------------------------------------------------------------------

_SLIDE_CONTENT: list[tuple[str, list[tuple[str, str, bool, int]], str]] = [
    # (title, [(text, hex_color_no_hash, bold, size_hundredths_pt)], bg_hex_no_hash)
    (
        "Guide",
        [
            ("Font size should not be smaller than 36, ideally 40", "000000", False, 2400),
            ("All slides should have a white background (except The Grace)", "000000", False, 2400),
            ("Search for songs in Worship Library or public hymn sources", "000000", False, 2400),
            ("Use 'New Revised Standard Version, Anglicised' (NRSVA) for Bible readings", "000000", False, 2400),
            ("Add user-supplied birthdays (name + date) to Slide 19 speaker notes", "000000", False, 2400),
            ("Include Slides 23-27 & 29 only when Communion is in the Order of Service", "000000", False, 2400),
        ],
        "FFFFFF",
    ),
    (
        "Hymns for today",
        [
            ("[Hymn Number] [Hymn Name]", "000000", False, 3600),
            ("R&S 34    Holy, holy, holy, Lord God almighty", "000000", False, 3600),
        ],
        "FFFFFF",
    ),
    (
        "Welcome to Riverside Community Church Service",
        [("The service will begin shortly", "000000", False, 3600)],
        "FFFFFF",
    ),
    ("Greetings and Welcome", [], "FFFFFF"),
    ("Call to Worship", [("XXX", "000000", False, 3600)], "FFFFFF"),
    (
        "Call to Worship",
        [("[Leader]", "000000", False, 4000), ("[Respond]", "0000FF", True, 4000)],
        "FFFFFF",
    ),
    ("Song", [("[Hymn Name]", "000000", False, 3600), ("[Hymn Number]", "000000", False, 3600)], "FFFFFF"),
    ("Prayer of Adoration & Confession", [], "FFFFFF"),
    ("Assurance of Pardon", [("XX", "000000", False, 3600)], "FFFFFF"),
    ("Sharing of Christ's Peace", [("Lighting a Candle of Peace", "000000", False, 3600)], "FFFFFF"),
    ("Prayers for the congregation", [], "FFFFFF"),
    ("Psalm XX", [("1 XX", "0000FF", True, 4000)], "FFFFFF"),
    ("Notices", [("XXX", "000000", False, 3600)], "FFFFFF"),
    ("Listening for God's Word", [], "FFFFFF"),
    ("[Book Name] [Chapter:Verse]", [("Read By [READER]", "000000", False, 2200), ("1 XXXXXXXX", "000000", False, 4000)], "FFFFFF"),
    (
        "[Book Name] [Chapter:Verse]",
        [
            ("Read By [READER]", "000000", False, 2200),
            ("This is the word of the Lord.", "000000", False, 3900),
            ("Thanks be to God.", "0000FF", True, 3900),
        ],
        "FFFFFF",
    ),
    ('Sermon: "[Sermon Title]"', [], "FFFFFF"),
    ("Musical Interlude", [], "FFFFFF"),
    ("Prayers of Intercession", [], "FFFFFF"),
    ("Offertory & Dedication", [], "FFFFFF"),
    (
        "Church Giving Details",
        [
            ("Bank: Example Community Bank (Synthetic)", "000000", True, 4400),
            ("Sort Code: 00-00-00", "000000", True, 4400),
            ("Account Number: 00000000", "000000", True, 4400),
        ],
        "FFFFFF",
    ),
    ("Offertory Prayer", [], "FFFFFF"),
    ("Holy Communion", [], "FFFFFF"),
    (
        "Holy Communion",
        [
            ("INVITATION", "000000", False, 4000),
            ("INSTITUTION NARRATIVE, THANKSGIVING", "000000", False, 4000),
            ("SHARING OF BREAD AND WINE", "000000", False, 4000),
        ],
        "FFFFFF",
    ),
    (
        "Holy Communion",
        [
            ("Lift up your hearts.", "000000", False, 4000),
            ("We lift them to the Lord.", "0000FF", True, 4000),
            ("Let us give thanks to the Lord our God.", "000000", False, 4000),
            ("It is right to give our thanks and praise.", "0000FF", True, 4000),
        ],
        "FFFFFF",
    ),
    (
        "Holy Communion",
        [
            ("Holy, holy, holy Lord, God of power and might,", "0000FF", True, 4000),
            ("heaven and earth are full of your glory. Hosanna in the highest.", "0000FF", True, 4000),
            ("Blessed is he who comes in the name of the Lord.", "000000", False, 4000),
            ("Hosanna in the highest.", "0000FF", True, 4000),
        ],
        "FFFFFF",
    ),
    (
        "Holy Communion",
        [
            ("Let us proclaim the mystery of faith:", "000000", False, 4000),
            ("Christ has died. Christ is risen. Christ will come again.", "0000FF", True, 4000),
            ("The peace of the Lord be always with you.", "000000", False, 4000),
            ("Peace be with you.", "0000FF", True, 4000),
        ],
        "FFFFFF",
    ),
    ("The Lord's Prayer", [], "FFFFFF"),
    (
        "Holy Communion",
        [
            ("INVITATION", "000000", False, 4000),
            ("INSTITUTION NARRATIVE, THANKSGIVING", "000000", False, 4000),
            ("SHARING OF BREAD AND WINE", "000000", False, 4000),
        ],
        "FFFFFF",
    ),
    ("Commission & Blessing", [], "FFFFFF"),
    (
        "The Grace",
        [
            (
                "May the grace of our Lord Jesus Christ, and the love of God, "
                "and the fellowship of the Holy Spirit be with us all, now and evermore. Amen!",
                "FFFFFF",
                True,
                4800,
            )
        ],
        "7030A0",
    ),
    ("Celebrations", [("Happy Birthday!!!!", "000000", False, 4000)], "FFFFFF"),
]


def _build_slide_xml(
    title: str,
    body_lines: list[tuple[str, str, bool, int]],
    bg_hex: str,
) -> str:
    title_color = "FFFFFF" if bg_hex == "7030A0" else "000000"
    paragraphs = []
    for text, color_hex, bold, sz in body_lines:
        b_attr = ' b="1"' if bold else ' b="0"'
        paragraphs.append(
            f'<a:p><a:r><a:rPr lang="en-GB" sz="{sz}"{b_attr}>'
            f'<a:solidFill><a:srgbClr val="{color_hex}"/></a:solidFill>'
            f'<a:latin typeface="Arial"/></a:rPr>'
            f"<a:t>{html.escape(text)}</a:t></a:r></a:p>"
        )
    body_xml = "".join(paragraphs) or "<a:p><a:endParaRPr lang=\"en-GB\"/></a:p>"
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
       xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
       xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
  <p:cSld>
    <p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg_hex}"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>
    <p:spTree>
      <p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
      <p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
      <p:sp>
        <p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>
        <p:spPr><a:xfrm><a:off x="457200" y="304800"/><a:ext cx="8229600" cy="1143000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
        <p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>
          <a:p><a:r><a:rPr lang="en-GB" sz="4400" b="1"><a:solidFill><a:srgbClr val="{title_color}"/></a:solidFill><a:latin typeface="Arial"/></a:rPr><a:t>{html.escape(title)}</a:t></a:r></a:p>
        </p:txBody>
      </p:sp>
      <p:sp>
        <p:nvSpPr><p:cNvPr id="3" name="Body"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>
        <p:spPr><a:xfrm><a:off x="457200" y="1600200"/><a:ext cx="8229600" cy="4800600"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
        <p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>{body_xml}</p:txBody>
      </p:sp>
    </p:spTree>
  </p:cSld>
</p:sld>"""


def generate_sanitized_pptx(output_path: Path) -> None:
    """Create a valid 32-slide 4:3 OpenXML `.pptx` Worship Template."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    n = len(_SLIDE_CONTENT)

    ct_slides = "".join(
        f'<Override PartName="/ppt/slides/slide{i}.xml" '
        f'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        for i in range(1, n + 1)
    )
    content_types = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
  {ct_slides}
</Types>"""

    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
</Relationships>"""

    sld_ids = "".join(
        f'<p:sldId id="{255 + i}" r:id="rId{i}"/>' for i in range(1, n + 1)
    )
    presentation_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
                xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
                xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
  <p:sldIdLst>{sld_ids}</p:sldIdLst>
  <p:sldSz cx="9144000" cy="6858000" type="screen4x3"/>
  <p:notesSz cx="6858000" cy="9144000"/>
</p:presentation>"""

    pres_rels_items = "".join(
        f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i}.xml"/>'
        for i in range(1, n + 1)
    )
    pres_rels = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  {pres_rels_items}
</Relationships>"""

    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("ppt/presentation.xml", presentation_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        for idx, (title, lines, bg) in enumerate(_SLIDE_CONTENT, 1):
            zf.writestr(f"ppt/slides/slide{idx}.xml", _build_slide_xml(title, lines, bg))


# ---------------------------------------------------------------------------
# 2. Synthetic `.docx` Order of Service fixtures (testing real OOXML quirks!)
# ---------------------------------------------------------------------------

_DOCX_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""

_DOCX_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

_DOCX_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
  <w:style w:type="paragraph" w:styleId="TextBody"><w:name w:val="TextBody"/></w:style>
  <w:style w:type="character" w:styleId="StrongEmphasis">
    <w:name w:val="StrongEmphasis"/>
    <w:rPr><w:b/></w:rPr>
  </w:style>
</w:styles>"""


def _docx_p(runs: list[tuple[str, str]]) -> str:
    """Build `<w:p>` from `[(text, mode)]` where mode is normal|bold|strong|strong_override_off|italic."""
    parts = []
    for text, mode in runs:
        if mode == "bold":
            rpr = "<w:rPr><w:b/></w:rPr>"
        elif mode == "strong":
            rpr = '<w:rPr><w:rStyle w:val="StrongEmphasis"/></w:rPr>'
        elif mode == "strong_override_off":
            rpr = '<w:rPr><w:rStyle w:val="StrongEmphasis"/><w:b w:val="false"/></w:rPr>'
        elif mode == "italic":
            rpr = "<w:rPr><w:i/></w:rPr>"
        else:
            rpr = ""
        sub = []
        for idx, seg in enumerate(text.split("\n")):
            if idx > 0:
                sub.append("<w:br/>")
            sub.append(f'<w:t xml:space="preserve">{html.escape(seg)}</w:t>')
        parts.append(f"<w:r>{rpr}{''.join(sub)}</w:r>")
    return f"<w:p>{''.join(parts)}</w:p>"


def _write_docx(path: Path, paragraphs: list[list[tuple[str, str]]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(_docx_p(p) for p in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _DOCX_CONTENT_TYPES)
        zf.writestr("_rels/.rels", _DOCX_RELS)
        zf.writestr("word/styles.xml", _DOCX_STYLES)
        zf.writestr("word/document.xml", doc_xml)


def generate_sample_docx_fixtures(sample_dir: Path) -> None:
    """Create 3 synthetic `.docx` fixtures covering standard, Advent, and Communion services."""
    # 1. Standard Non-Communion Sunday (uses StrongEmphasis + <w:b val="false"/> override!)
    _write_docx(
        sample_dir / "sunday_standard_no_communion.docx",
        [
            [("Call to Worship", "strong"), ("\nFrom north, south, east and west, we gather in peace.", "normal")],
            [("God will restore us,\nlighting the way to a haven.", "strong")],
            [("In the turmoil of each week we seek wholeness.", "normal")],
            [("God will restore us,\nlighting the way to a haven.", "strong")],
            [("Opening Prayer", "strong")],
            [("Creator of morning light, thank you for walking with us each day. ", "strong_override_off"), ("Amen.", "bold")],
            [("Hymn: R&S 34 – ", "bold"), ("Holy, Holy, Holy", "normal")],
            [("Prayer of Confession", "strong"), ("\nGod of compassion, renew our love for our neighbours.", "normal")],
            [("Words of Assurance", "strong"), ("\nThrough grace we are forgiven and restored. ", "normal"), ("Thanks be to God.", "bold")],
            [("Psalm Reading: ", "bold"), ("Psalm 80:1-7, 17-19", "normal")],
            [("Notices:", "bold")],
            [("Scripture Reading: ", "bold"), ("Mark 13:24-37", "normal")],
            [("Hymn: R&S 67 – ", "bold"), ("Immortal, Invisible, God Only Wise", "normal")],
            [('Sermon: "Walking in Watchful Hope"', "bold")],
            [("Prayers of Intercession", "bold")],
            [("Offertory/Dedication", "bold")],
            [("God of grace, receive our gifts for service in this community. ", "normal"), ("Amen.", "bold")],
            [("Closing Hymn: R&S 126 – ", "bold"), ("O Come, O Come, Emmanuel", "normal")],
            [("Benediction", "bold")],
            [("Go in peace to love and serve the Lord. ", "normal"), ("Amen.", "bold")],
        ],
    )

    # 2. Advent Multi-Reading Service with Canticle, Inline Chorus & Early Lord's Prayer
    _write_docx(
        sample_dir / "advent_multi_reading_canticle.docx",
        [
            [("Welcome", "bold"), (" to everyone joining in person or online.", "normal")],
            [("Opening Prayer", "bold"), ("\nLoving God, open our hearts to joy and service. ", "normal"), ("Amen.", "bold")],
            [("Hymns/songs\tR&S 34 – Holy, Holy, Holy\n\tR&S 135 – Joy to the World", "normal")],
            [("Prayer of Confession", "bold")],
            [("Gracious God, forgive us when our love grows cold.", "normal")],
            [("Assurance", "bold"), ("\nGod's forgiveness is freely given.\n", "normal"), ("Thanks be to God, Alleluia.", "bold")],
            [("The Lord’s prayer", "bold")],
            [("Mary’s song", "bold"), (": Luke 1:46-54 (read together)", "normal")],
            [("Advent Candle - 3", "bold")],
            [("Reader One:", "bold"), (" In a world of uncertainty, we wait in joy.", "normal")],
            [("Congregation:", "bold")],
            [("Faced with anxiety, we choose joy and work for peace in our community.", "bold")],
            [("- Light the third candle of the Advent wreath.", "italic")],
            [("Chorus", "bold")],
            [("Shine in our hearts, shine through the darkness,", "normal")],
            [("Shine in your church gathered today.", "normal")],
            [("Notices", "bold")],
            [("Bible Readings", "bold"), ("\tIsaiah 61:1-4, 8-11\n\tLuke 4:16-20", "normal")],
            [("Sermon: The Year of the Lord", "bold")],
            [("Intercessory Prayers", "bold")],
            [("Offertory and dedication", "bold")],
            [("Benediction", "bold")],
            [("May the hope and joy of Advent surround you today and always. ", "normal"), ("Amen.", "bold")],
        ],
    )

    # 3. Communion Sunday Service (retains Slides 23-27 & 29!)
    _write_docx(
        sample_dir / "sunday_with_communion.docx",
        [
            [("Call to Worship", "bold")],
            [("The Lord is here.", "normal")],
            [("His Spirit is with us.", "bold")],
            [("Hymn: R&S 34 – Holy, Holy, Holy", "normal")],
            [("Prayer of Adoration & Confession", "bold")],
            [("Merciful God, we come humbly to your table. ", "normal"), ("Amen.", "bold")],
            [("Psalm Reading: Psalm 23:1-6", "normal")],
            [("Scripture Reading: John 3:16-17", "normal")],
            [('Sermon: "Gathered at One Table"', "bold")],
            [("Prayers of Intercession", "bold")],
            [("Offertory & Dedication", "bold")],
            [("Holy Communion", "bold")],
            [("We gather around the table for the Breaking of Bread and The Lord's Prayer.", "normal")],
            [("Closing Hymn: R&S 67 – Immortal, Invisible, God Only Wise", "normal")],
            [("Benediction", "bold")],
            [("Go in the peace of Christ. ", "normal"), ("Amen.", "bold")],
        ],
    )


def main() -> None:
    generate_sanitized_pptx(ROOT / "templates" / "worship_template_sanitized.pptx")
    generate_sample_docx_fixtures(ROOT / "data" / "sample_oos")


if __name__ == "__main__":
    main()
