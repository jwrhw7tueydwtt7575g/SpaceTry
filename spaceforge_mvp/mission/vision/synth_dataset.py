"""Seeded OpenCV scenes and YOLO labels. Images are BGR, boxes are normalized."""
from __future__ import annotations

import argparse
import math
from pathlib import Path

import cv2
import numpy as np

from . import CLASSES, SIZE


def sprite(kind, rng):
    """Layer painted parts at 128 px before rotation and antialiased resizing."""
    img = np.zeros((144, 144, 4), np.uint8)
    mid = (72, 72)
    steel, white = (65, 55, 46, 255), (247, 241, 227, 255)
    ice, heat = (246, 210, 68, 255), (53, 126, 251, 255)
    if kind == "asteroid":
        angles = np.arange(16) * (math.pi / 8)
        points = np.stack((np.cos(angles), np.sin(angles)), axis=-1)
        points = np.int32(72 + points * rng.uniform(40, 64, (16, 1)))
        for i, point in enumerate(points):
            level = int((115 + 53 * math.sin(angles[i])) * rng.uniform(.55, 1.35))
            cv2.fillConvexPoly(img, np.array([mid, point, points[(i+1) % 16]], np.int32),
                               (int(.88 * level), level, int(1.1 * level), 255))
        for _ in range(9):
            cv2.circle(img, tuple(rng.integers(45, 99, 2)), int(rng.integers(3, 10)), steel, -1)
    elif kind == "debris":
        for i in range(1, 10):
            cv2.line(img, (10*i, 72), (119, 72), (248, 218, 102, 25*i), i)
        cv2.circle(img, (119, 72), 10, white, -1)
    elif kind == "rocket":
        paint = [white, white, white, heat, steel, (72, 72, 230, 255)][rng.integers(6)]
        span = int(rng.integers(23, 49))
        for sign in (1, -1):
            cv2.fillConvexPoly(img, np.int32([[72, 40], [72 + sign*span, 96], [72 + sign*span, 105],
                                             [72, 98]]), paint)
            cv2.line(img, (72 + sign*span, 104), (72, 100), heat, 4)
        cv2.rectangle(img, (61, 95), (83, 113), steel, -1)
        cv2.fillConvexPoly(img, np.int32([[72, 5], [85, 35], [87, 103], [57, 103], [59, 35]]), paint)
        cv2.line(img, (61, 87), (83, 87), heat, 6)
        cv2.ellipse(img, (72, 37), (9, 16), 0, 0, 360, (55, 36, 24, 255), -1)
        cv2.line(img, (60, 43), (60, 97), white, 2)
        if rng.random() < .75:
            cv2.fillConvexPoly(img, np.int32([[62, 112], [82, 112], [72, 143]]), heat if rng.random() < .5 else ice)
            cv2.line(img, (72, 112), (72, 126), white, 6)
    elif kind == "landing_pad":
        height = int(rng.integers(16, 59))
        for r, color, thickness in ((62, steel, -1), (56, (160, 244, 69, 255), 5), (38, white, 3)):
            cv2.ellipse(img, mid, (r, int(r * height / 60)), 0, 0, 360, color, thickness)
        for x in (61, 83):
            cv2.line(img, (x, 72-height//3), (x, 72+height//3), white, 5)
        cv2.line(img, (61, 72), (83, 72), white, 4)
    else:
        cv2.line(img, (12, 72), (132, 72), white, 6)
        for x in (8, 94):
            cv2.rectangle(img, (x, 50), (x+42, 94), (185, 89, 32, 255), -1)
            for i in range(0, 45, 10):
                cv2.line(img, (x+i, 50), (x+i, 94), ice, 2)
            for y in (50, 72, 94):
                cv2.line(img, (x, y), (x+42, y), white, 2)
        cv2.rectangle(img, (61, 27), (83, 117), white, -1)
        cv2.circle(img, mid, 17, steel, -1)
        cv2.circle(img, mid, 14, heat, 4)
    angle = rng.uniform(-180, 180) if kind != "landing_pad" else rng.uniform(-25, 25)
    img = cv2.warpAffine(img, cv2.getRotationMatrix2D(mid, angle, 1), (144, 144))
    x, y, w, h = cv2.boundingRect(img[:, :, 3])
    return img[y:y+h, x:x+w]


def sample(seed: int, single: str | None = None):
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 16, (10, 10, 3), np.uint8)
    base[:, :, 0] += rng.integers(0, 25)
    img = cv2.resize(base, (SIZE, SIZE), interpolation=cv2.INTER_CUBIC)
    count = rng.integers(150, 600)
    img[rng.integers(SIZE, size=count), rng.integers(SIZE, size=count)] = rng.integers(50, 240, (count, 1))
    if rng.random() < .83:
        r = int(rng.integers(200, 700))
        center = (int(rng.integers(-60, 380)), int(r + rng.uniform(.25, .97) * SIZE))
        color = [(130, 68, 25), (43, 69, 134), (89, 82, 77)][rng.integers(3)]
        cv2.circle(img, center, r+2, (171, 150, 96), -1, cv2.LINE_AA)
        cv2.circle(img, center, r, color, -1, cv2.LINE_AA)
        for _ in range(30):
            p = tuple(rng.integers(SIZE, size=2))
            if math.dist(center, p) < r - 12:
                cv2.ellipse(img, p, (int(rng.integers(4, 34)), 4), -25, 0, 360,
                            tuple(int(v * rng.uniform(.8, 1.5)) for v in color), -1)
    # Unlabelled sun glints, trajectory lines and distant lights.
    if rng.random() < .35:
        cv2.line(img, (0, int(rng.integers(SIZE))), (SIZE, int(rng.integers(SIZE))), (167, 116, 70), 1)
    if rng.random() < .25:
        cv2.circle(img, tuple(rng.integers(SIZE, size=2)), int(rng.integers(2, 12)), (180, 224, 252), -1)
    border = int(rng.uniform(0, 80)) if rng.random() < .65 else 0
    boxes = []
    labels = [CLASSES.index(single)] if single else rng.integers(len(CLASSES), size=rng.integers(1, 6))
    for label in labels:
        shape = sprite(CLASSES[label], rng)
        extent = int(rng.uniform(*[(15, 62), (21, 67), (36, 137), (29, 99), (38, 122)][label]))
        scale = extent / max(shape.shape[:2])
        w, h = (max(4, round(k*scale)) for k in (shape.shape[1], shape.shape[0]))
        for _ in range(24):
            x, y = int(rng.integers(SIZE-w)), int(rng.integers(border, SIZE-h-border))
            cx, cy = (x+w/2)/SIZE, (y+h/2)/SIZE
            if all(abs(cx-a) > .43*(ww+w/SIZE) or abs(cy-b) > .43*(hh+h/SIZE)
                   for _, a, b, ww, hh in boxes):
                break
        else:
            continue
        small = cv2.resize(shape, (w, h), interpolation=cv2.INTER_AREA)
        alpha = small[:, :, 3:] / 255.
        roi = img[y:y+h, x:x+w]
        obj = small[:, :, :3] * np.linspace(rng.uniform(.48, .95), rng.uniform(.82, 1.4), w)[None, :, None]
        roi[:] = np.clip(roi * (1-alpha) + alpha * obj, 0, 255)
        if rng.random() < .12:
            roi[:max(1,h//8)] = (29, 24, 20)
        boxes.append((int(label), cx, cy, w/SIZE, h/SIZE))
    if rng.random() < .27:
        img = cv2.GaussianBlur(img, (3, 3), .7)
    if rng.random() < .13:
        img = cv2.blur(img, (4, 1))
    if rng.random() < .45:
        img = np.clip(img.astype(np.int16) + rng.integers(-6, 7, img.shape, dtype=np.int16), 0, 255).astype(np.uint8)
    if border:
        img[:border] = img[-border:] = 0
    return img, boxes


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--count", type=int, default=500)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    for sub in ("images", "labels"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)
    for index in range(args.seed, args.seed + args.count):
        image, labels = sample(index)
        cv2.imwrite(str(args.out / "images" / f"{index}.jpg"), image)
        (args.out / "labels" / f"{index}.txt").write_text("".join(
            " ".join(str(v) for v in row) + "\n" for row in labels))
