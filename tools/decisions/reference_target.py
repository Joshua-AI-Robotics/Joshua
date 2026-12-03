import cv2
import numpy as np

from ai.inference.motor_policy import Rgb8


def _reduced_rgb(frame: Rgb8):
    if (
        min(frame.height, frame.width) < 4
        or len(frame.pixels) != frame.width * frame.height * 3
    ):
        raise ValueError("Invalid RGB reference or frame")
    pixels = np.frombuffer(frame.pixels, np.uint8).reshape(frame.height, frame.width, 3)
    return cv2.resize(
        pixels,
        (frame.width // 4, frame.height // 4),
        interpolation=cv2.INTER_AREA,
    )


class ReferenceTarget:
    def __init__(self, crop: Rgb8):
        rgb = _reduced_rgb(crop)
        self.templates = []
        for scale in np.geomspace(0.45, 1.55, 16):
            size = tuple(round(length * scale) for length in rgb.shape[1::-1])
            if min(size) < 8:
                continue
            patch = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
            if gray.std() >= 8:
                self.templates.append((gray, cv2.cvtColor(patch, cv2.COLOR_RGB2LAB)))
        if not self.templates:
            raise ValueError("Reference crop needs a larger, visibly patterned surface")

    def centers(self, frame: Rgb8) -> tuple[float, ...]:
        rgb = _reduced_rgb(frame)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
        matches = []
        for template, colors in self.templates:
            h, w = template.shape
            if h > gray.shape[0] or w > gray.shape[1]:
                continue
            scores = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
            maxima = (scores >= 0.80) & (scores == cv2.dilate(scores, None))
            for y, x in zip(*np.nonzero(maxima)):
                patch = lab[y : y + h, x : x + w]
                light, a, b, _ = cv2.mean(cv2.absdiff(patch, colors))
                if light <= 40 and max(a, b) <= 8:
                    matches.append((scores[y, x], x + w / 2, y + h / 2, w, h))
        locations = []
        for match in sorted(matches, reverse=True):
            _, x, y, w, h = match
            if all(
                abs(x - cx) > min(w, cw) / 3 or abs(y - cy) > min(h, ch) / 3
                for _, cx, cy, cw, ch in locations
            ):
                locations.append(match)
        return tuple(float(x / gray.shape[1]) for _, x, _, _, _ in locations)
