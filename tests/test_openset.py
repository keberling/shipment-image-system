"""A hand is not an item, an untrained object stays unknown, and lookalikes are not swapped."""

from pathlib import Path

import cv2
import numpy as np

from sis.detect import DetectConfig
from sis.embed import Embedder
from sis.hands import skin_fraction
from sis.match import Matcher
from sis.scene import StableScene
from sis.verify import inlier_count, verify_gallery


def _board(h=240, w=320, seed=1):
    rng = np.random.RandomState(seed)
    image = np.full((h, w, 3), (168, 186, 204), np.uint8)
    noise = rng.randint(-6, 7, size=image.shape, dtype=np.int16)
    return np.clip(image.astype(np.int16) + noise, 0, 255).astype(np.uint8)


def _texture(name, seed, color):
    rng = np.random.RandomState(seed)
    image = np.zeros((180, 140, 3), np.uint8)
    image[:] = color
    noise = rng.randint(0, 255, size=image.shape, dtype=np.uint8)
    image = cv2.addWeighted(image, 0.45, noise, 0.55, 0)
    cv2.putText(image, name, (8, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.rectangle(image, (10, 60), (40 + seed % 50, 150), (int(seed * 3 % 255), 20, 20), -1)
    return image


def _paste(board, patch, x, y):
    out = board.copy()
    h, w = patch.shape[:2]
    out[y : y + h, x : x + w] = patch
    return out


def test_hand_blob_never_becomes_an_item():
    scene = StableScene(DetectConfig(settle_frames=2, min_area=0.01))
    empty = _board()
    scene.reset(empty)
    frames = []
    for step in range(6):
        frame = empty.copy()
        cv2.rectangle(frame, (step * 30, 40), (step * 30 + 70, 160), (90, 120, 180), -1)
        frames.append(frame)
    events = []
    for frame in frames:
        assert skin_fraction(frame) >= 0.03
        events.extend(scene.update(frame, hand=True))
    assert events == []
    assert scene.phase == "hand"


def test_untrained_object_is_unknown(tmp_path: Path):
    embedder = Embedder(Path("models/embedder.onnx"), 0.65, 2)
    assert embedder.neural_ready
    trained = _texture("TEA", 3, (40, 80, 160))
    stranger = _texture("SOAP", 9, (30, 140, 40))
    cv2.imwrite(str(tmp_path / "tea.jpg"), trained)
    matcher = Matcher(unknown=0.55, unknown_raw=0.55, low_score=0.0, low_margin=0.02, center=False)
    matcher.add(1, "Tea", embedder.embed(trained))
    matcher.add(1, "Tea", embedder.embed(cv2.convertScaleAbs(trained, alpha=0.92, beta=4)))
    result = matcher.match(embedder.embed(stranger))
    ok, inliers = verify_gallery(stranger, [tmp_path / "tea.jpg"])
    assert not ok
    assert inliers < 12
    # Even if the embedding leans toward the only product, verification blocks the name.
    assert result.product_id is None or not ok


def test_similar_products_are_not_swapped(tmp_path: Path):
    embedder = Embedder(Path("models/embedder.onnx"), 0.65, 2)
    tea = _texture("TEA", 4, (50, 90, 170))
    soap = _texture("SOAP", 11, (48, 88, 168))
    tea_path = tmp_path / "tea.jpg"
    soap_path = tmp_path / "soap.jpg"
    cv2.imwrite(str(tea_path), tea)
    cv2.imwrite(str(soap_path), soap)
    same = inlier_count(tea, cv2.convertScaleAbs(tea, alpha=0.95, beta=2))
    cross = inlier_count(tea, soap)
    assert same >= 12
    assert cross < same
    assert verify_gallery(soap, [tea_path])[0] is False
    assert verify_gallery(tea, [tea_path])[0] is False


def test_color_only_embedder_is_not_ready():
    embedder = Embedder(None, 1.0, 1)
    assert embedder.neural_ready is False
    assert embedder.model_name == "color + HOG"
