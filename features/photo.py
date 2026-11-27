"""Photo to service request (Chapter 2): an inspiration photo becomes a structured request.

Steps:
1. Prepare the photo in code, before any API call (privacy safeguard):
   - faces are detected (OpenCV) and blurred; the model only needs the hair;
   - metadata (EXIF, including any GPS location) is dropped by re-encoding;
   - the photo is shrunk to at most 768 px and sent in low-detail mode: a fixed charge per image
     (gpt-4o-mini bills it as 2,833 tokens; measured about 3,300 prompt tokens per call).
   If face detection isn't available, the photo is not sent (fails closed).
   A photo too blurry to read (sharpness below MIN_SHARPNESS) is not sent either: the client
   gets the fallback at once, with no model call. (Added Nov 27: at low detail the model read a
   heavily blurred photo with "high" confidence.)
2. gpt-4o-mini (vision) returns a structured request: service, length, texture, color work,
   style notes, confidence, a search phrase, or a fallback message for hard photos.
3. Code checks the fields and adds time and price band from the service menu (the model never
   quotes prices).
4. The search phrase feeds the stylist search (integration: photo request > stylist search).

Demo photos are synthetic: made by tools/make_demo_photos.py with an image model (Chapter 2
generation). data/photos/photos.json lists them with the answer we expect, which is also the
canned answer in cached mode when a photo has no recording.
"""

import base64
import hashlib
import io
import json
from pathlib import Path

from .booking_tools import SERVICES
from .llm import ROOT
from .photo_prompts import PHOTO_SYSTEM_PROMPT, PROMPT_VERSION

FEATURE = "photo_request"
PHOTO_DIR = ROOT / "data" / "photos"
MANIFEST = PHOTO_DIR / "photos.json"
MAX_SIDE = 768
MIN_SHARPNESS = 10.0  # variance of the Laplacian; demo photos score 33 to 368, the blurred one 1.8
PREP_VERSION = "p1"  # bump if the preparation steps change (part of the replay key)

ENUMS = {
    "hair_length": ("short", "medium", "long", "unclear"),
    "texture": ("straight", "wavy", "curly", "coily", "unclear"),
    "color_work": ("none", "all-over color", "highlights", "balayage", "vivid color", "unclear"),
    "confidence": ("high", "medium", "low"),
}


class FaceCheckUnavailable(RuntimeError):
    pass


def load_manifest():
    if not MANIFEST.exists():
        return []
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


# ---------- 1. prepare (privacy and cost) ----------

def _face_detector():
    try:
        import cv2
    except ImportError as e:
        raise FaceCheckUnavailable("OpenCV is not installed, so faces can't be blurred.") from e
    path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    if not path.exists():
        raise FaceCheckUnavailable("OpenCV's face model is missing (install opencv-python-headless<5).")
    return cv2, cv2.CascadeClassifier(str(path))


def prepare(image_bytes):
    """Return (jpeg_bytes, info). Raises FaceCheckUnavailable rather than send an unchecked photo."""
    from PIL import Image, ImageFilter, ImageOps
    import numpy as np

    cv2, detector = _face_detector()
    img = Image.open(io.BytesIO(image_bytes))
    original_size = img.size
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    gray = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())  # measured before any face blur
    faces = detector.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(40, 40))
    for (x, y, w, h) in [tuple(int(v) for v in f) for f in faces]:
        pad = int(0.2 * max(w, h))
        box = (max(0, x - pad), max(0, y - pad), min(img.width, x + w + pad), min(img.height, y + h + pad))
        img.paste(img.crop(box).filter(ImageFilter.GaussianBlur(radius=max(12, w // 6))), box)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85)  # re-encoding drops EXIF and other metadata
    return out.getvalue(), {"faces_blurred": int(len(faces)), "original_size": original_size,
                            "sent_size": img.size, "metadata_removed": True, "detail": "low",
                            "sharpness": round(sharpness, 1)}


# ---------- 2. vision call ----------

def _services_line():
    return ", ".join(SERVICES)


def vision_messages(jpeg):
    url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
    return [{"role": "system", "content": PHOTO_SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": f"Services: {_services_line()}\n\nRead this inspiration photo."},
                {"type": "image_url", "image_url": {"url": url, "detail": "low"}}]}]


def _canned(photo_sha):
    for p in load_manifest():
        if p.get("sha256") == photo_sha and p.get("expected"):
            return json.dumps({**p["expected"], "style_notes": "[canned] " + p["expected"].get("style_notes", "")})
    return json.dumps({"usable": False, "service": "unclear", "hair_length": "unclear", "texture": "unclear",
                       "color_work": "unclear", "style_notes": "[canned] no recorded run for this photo",
                       "confidence": "low", "search_query": "",
                       "fallback_message": "[canned] No recorded run for this photo. Add an API key to read it."})


def validate(text):
    try:
        r = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None, ["the reply was not valid JSON"]
    if not isinstance(r, dict):
        return None, ["the reply was not a JSON object"]
    problems = []
    if not isinstance(r.get("usable"), bool):
        problems.append("usable must be true or false")
    if r.get("service") not in list(SERVICES) + ["unclear"]:
        problems.append(f"service '{r.get('service')}' is not on the menu")
        r["service"] = "unclear"
    for k, allowed in ENUMS.items():
        if r.get(k) not in allowed:
            problems.append(f"{k} '{r.get(k)}' is not allowed")
            r[k] = "unclear" if "unclear" in allowed else "low"
    # The service must agree with the color work the model saw (Nov 27 run: color_work
    # "balayage" with service "color").
    if r.get("usable") and r.get("color_work") in ("balayage", "highlights") and r.get("service") in ("color", "unclear"):
        problems.append(f"service '{r['service']}' changed to '{r['color_work']}' to match the color work seen")
        r["service"] = r["color_work"]
    if r.get("usable") is False and not r.get("fallback_message"):
        problems.append("an unusable photo needs a fallback message")
        r["fallback_message"] = "Could you send a clearer photo of the hair, or describe the look?"
    return r, problems


def analyze(image_bytes, llm):
    """Prepare the photo, read it, check the result. Returns a dict for the UI."""
    sha = hashlib.sha256(image_bytes).hexdigest()
    jpeg, info = prepare(image_bytes)
    if info["sharpness"] < MIN_SHARPNESS:
        req = {"usable": False, "service": "unclear", "hair_length": "unclear", "texture": "unclear",
               "color_work": "unclear", "style_notes": "too blurry to read", "confidence": "low",
               "search_query": "", "fallback_message": "This photo is too blurry to read. Could you send a sharper photo of the hair?"}
        return {"photo_sha256": sha, "prep": info, "sent_jpeg": jpeg, "request": req, "problems": [],
                "raw": "", "source": "code", "quality_gate": True}
    text, source = llm.chat(vision_messages(jpeg), feature=FEATURE, tag="vision",
                            fallback=lambda: _canned(sha), temperature=0, json_mode=True,
                            cache_key={"photo_sha256": sha, "prep": PREP_VERSION, "prompt": PHOTO_SYSTEM_PROMPT})
    req, problems = validate(text)
    if req and req.get("service") in SERVICES:
        svc = SERVICES[req["service"]]
        req["menu"] = {"name": svc["name"], "minutes": svc["minutes"], "price_band": svc["price_band"]}
    return {"photo_sha256": sha, "prep": info, "sent_jpeg": jpeg, "request": req, "problems": problems,
            "raw": text, "source": source}
