from redactyourdocs.models import Box
from redactyourdocs.textmap import Line, Word, build_page


def w(text, x0, y0=10, h=10, cw=5, page=0, chars=False):
    b = Box(page=page, x0=x0, y0=y0, x1=x0 + cw * len(text), y1=y0 + h)
    cb = [Box(page=page, x0=x0 + i * cw, y0=y0, x1=x0 + (i + 1) * cw, y1=y0 + h) for i in range(len(text))] if chars else None
    return Word(text=text, box=b, char_boxes=cb)


def test_line_text_and_partial_boxes():
    ln = Line(words=[w("SSN:536-22-1234", 0, chars=True), w("ok", 100)])
    assert ln.text == "SSN:536-22-1234 ok"
    boxes = ln.span_to_boxes(4, 15)
    assert len(boxes) == 1
    assert abs(boxes[0].x0 - 20) < 1e-6 and abs(boxes[0].x1 - 75) < 1e-6


def test_multi_word_span_union():
    ln = Line(words=[w("John", 0), w("Smith", 40), w("tail", 100)])
    boxes = ln.span_to_boxes(0, 10)
    assert len(boxes) == 1 and boxes[0].x0 == 0 and boxes[0].x1 == 65


def test_ocr_proportional_slice():
    ln = Line(words=[w("ID123456789", 0, cw=4)])
    boxes = ln.span_to_boxes(2, 11)
    assert abs(boxes[0].x0 - 8) < 1e-6 and abs(boxes[0].x1 - 44) < 1e-6


def test_page_lines_and_cross_line_span():
    words = [w("John", 0, 10), w("Smith", 24, 10), w("1234", 0, 30), w("Elm", 24, 30)]
    pt = build_page(0, 200, 100, words)
    assert pt.text == "John Smith\n1234 Elm"
    s = pt.text.index("Smith")
    e = pt.text.index("Elm") + 3
    boxes = pt.span_to_boxes(s, e)
    assert len(boxes) == 2 and boxes[0].y0 == 10 and boxes[1].y0 == 30


def test_line_grouping_tolerates_jitter():
    words = [w("a", 0, 10.0), w("b", 20, 11.5), w("c", 40, 9.0), w("d", 0, 25)]
    pt = build_page(0, 100, 100, words)
    assert [ln.text for ln in pt.lines] == ["a b c", "d"]
