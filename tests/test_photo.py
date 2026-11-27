"""Tests for the photo request: privacy prep, fail-closed face check, output checks (no key, no cost)."""
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image

from features import photo as P


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def chat(self, messages, **kw):
        self.calls += 1
        return self.reply, "live"


def png(size=(1200, 900), exif=False):
    from PIL import ImageDraw
    img = Image.new("RGB", size, (160, 110, 80))
    d = ImageDraw.Draw(img)
    for x in range(0, size[0], 24):  # texture, so the sharpness gate lets it through
        d.line([(x, 0), (x, size[1])], fill=(40, 30, 20), width=3)
    buf = io.BytesIO()
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "PhoneMaker"  # camera make: stands in for any metadata
        img.save(buf, format="JPEG", exif=ex)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


GOOD = json.dumps({"usable": True, "service": "balayage", "hair_length": "long", "texture": "wavy",
                   "color_work": "balayage", "style_notes": "copper balayage", "confidence": "high",
                   "search_query": "copper balayage", "fallback_message": None})


def test_prepare_resizes_and_drops_metadata():
    jpeg, info = P.prepare(png(exif=True))
    assert max(info["sent_size"]) <= P.MAX_SIDE and info["faces_blurred"] == 0
    assert not Image.open(io.BytesIO(jpeg)).getexif()


def test_photo_not_sent_without_face_check():
    def broken():
        raise P.FaceCheckUnavailable("no OpenCV")
    real, P._face_detector = P._face_detector, broken
    llm = FakeLLM(GOOD)
    try:
        P.analyze(png(), llm)
        assert False, "should have refused"
    except P.FaceCheckUnavailable:
        assert llm.calls == 0
    finally:
        P._face_detector = real


def test_menu_time_and_price_come_from_code():
    r = P.analyze(png(), FakeLLM(GOOD))
    assert r["request"]["menu"]["minutes"] == 180 and r["problems"] == []


def test_bad_fields_are_corrected_and_reported():
    bad = json.dumps({"usable": False, "service": "keratin treatment", "hair_length": "very long",
                      "texture": "wavy", "color_work": "none", "style_notes": "", "confidence": "sure",
                      "search_query": "", "fallback_message": None})
    r = P.analyze(png(), FakeLLM(bad))
    req = r["request"]
    assert req["service"] == "unclear" and req["hair_length"] == "unclear" and req["confidence"] == "low"
    assert req["fallback_message"] and len(r["problems"]) == 4


def test_unknown_photo_in_cached_mode_is_canned_fallback():
    import tempfile
    from features.llm import LLM
    r = P.analyze(png((640, 480)), LLM(api_key="", runs_dir=tempfile.mkdtemp()))
    assert r["source"] == "canned" and r["request"]["usable"] is False


def test_blurry_photo_gets_fallback_without_a_model_call():
    from PIL import ImageDraw, ImageFilter
    img = Image.new("RGB", (800, 600), (200, 150, 100))
    d = ImageDraw.Draw(img)
    for x in range(0, 800, 20):
        d.line([(x, 0), (x, 600)], fill=(20, 20, 20), width=3)
    sharp, blurred = io.BytesIO(), io.BytesIO()
    img.save(sharp, format="PNG")
    img.filter(ImageFilter.GaussianBlur(radius=25)).save(blurred, format="PNG")
    llm = FakeLLM(GOOD)
    assert P.analyze(sharp.getvalue(), llm)["source"] == "live"
    r = P.analyze(blurred.getvalue(), llm)
    assert r["source"] == "code" and r["request"]["usable"] is False and llm.calls == 1


def test_service_follows_the_color_work_seen():
    reply = json.loads(GOOD)
    reply["service"] = "color"
    r = P.analyze(png(), FakeLLM(json.dumps(reply)))
    assert r["request"]["service"] == "balayage" and r["request"]["menu"]["minutes"] == 180


def test_prompt_in_prompts_md():
    assert P.PHOTO_SYSTEM_PROMPT in (ROOT / "prompts.md").read_text(encoding="utf-8")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
