from earlyz.engine.fixer import _VERIFIERS


def test_document_wide_postprocess_actions_are_registered():
    for action in (
        "strip_style_numbering",
        "convert_ole_to_image",
        "clean_heading_text",
        "normalize_image_paragraphs",
    ):
        assert action in _VERIFIERS
