"""Small contour classifier for bright silhouettes in a dark flight feed."""
from __future__ import annotations

import math
import numpy as np

try:
    import cv2
except ImportError:
    cv2 = None


def detect(image):
    if cv2 is None:
        return []
    h, w = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mask = cv2.threshold(gray, 55, 255, cv2.THRESH_BINARY)[1]
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    boxes = []
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:64]:
        x, y, bw, bh = cv2.boundingRect(contour)
        area = cv2.contourArea(contour)
        if area < 18 or bw * bh > .26 * w * h or min(bw, bh) < 3:
            continue
        roi = image[y:y+bh, x:x+bw]
        blue, green, red = cv2.split(roi)
        cyan = np.mean((blue > 112) & (blue > red.astype(float)*1.45))
        lime = np.mean((green > 112) & (green > red.astype(float)*1.4) & (green > blue))
        circularity = 4*math.pi*area / max(1., cv2.arcLength(contour, True)**2)
        if lime > .025 and bw >= bh:
            label = "landing_pad"
        elif cyan > .08 and bw > 1.3*bh and bh > 11:
            label = "station"
        elif max(bw, bh) > 3*min(bw, bh) or (circularity < .4 and max(bw, bh) < 44):
            label = "debris"
        elif bh > 1.6*bw and bh > 20:
            label = "rocket"
        elif circularity > .45:
            label = "asteroid"
        else:
            continue
        boxes.append(dict(label=label, confidence=.45, x=x/w, y=y/h, w=bw/w, h=bh/h))
    return boxes[:20]
