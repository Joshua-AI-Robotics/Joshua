import math

from PIL import Image

from ai.models.decisions.adapter import ChoiceQuery, png_input

COCO_CLASSES = (
    "person|bicycle|car|motorcycle|airplane|bus|train|truck|boat|traffic light|"
    "fire hydrant|stop sign|parking meter|bench|bird|cat|dog|horse|sheep|cow|"
    "elephant|bear|zebra|giraffe|backpack|umbrella|handbag|tie|suitcase|frisbee|"
    "skis|snowboard|sports ball|kite|baseball bat|baseball glove|skateboard|"
    "surfboard|tennis racket|bottle|wine glass|cup|fork|knife|spoon|bowl|banana|"
    "apple|sandwich|orange|broccoli|carrot|hot dog|pizza|donut|cake|chair|couch|"
    "potted plant|bed|dining table|toilet|tv|laptop|mouse|remote|keyboard|"
    "cell phone|microwave|oven|toaster|sink|refrigerator|book|clock|vase|scissors|"
    "teddy bear|hair drier|toothbrush"
).split("|")

IDENTITY_INSTRUCTIONS = (
    "Find the target described by the operator. First inspect the full frame. "
    "The labeled images are crops of that SAME frame, showing the same scene. "
    "Select the tight crop of the matching object "
    "only if its identity and requested attributes are visible. "
    "Select target_absent if there is no match in the frame. "
    "Select uncertain for multiple matching objects, an unboxed match, or doubt."
)


HUES = {
    "red": ((0, 10), (170, 179)),
    "orange": ((5, 22),),
    "yellow": ((20, 38),),
    "green": ((35, 90),),
    "blue": ((93, 135),),
    "purple": ((128, 165),),
    "pink": ((150, 179), (0, 6)),
    "brown": ((2, 24),),
}
NEUTRALS = {"black", "white", "gray", "grey"}


def target_attributes(description):
    words = description.casefold().split()
    color = None
    if len(words) > 1 and (words[0] in HUES or words[0] in NEUTRALS):
        color, *words = words
    noun = " ".join(words)
    category = {
        "mug": "cup",
        "coffee cup": "cup",
        "coffee mug": "cup",
        "water bottle": "bottle",
    }.get(noun, noun)
    if category in COCO_CLASSES:
        return category, color
    return None, None


def color_fraction(frame, box, color):
    import cv2
    import numpy as np

    x1, y1, x2, y2 = box
    dx, dy = (x2 - x1) // 6, (y2 - y1) // 6
    image = np.frombuffer(frame.pixels, dtype=np.uint8).reshape(
        frame.height, frame.width, 3
    )
    center = image[y1 + dy : y2 - dy, x1 + dx : x2 - dx]
    sample = cv2.resize(center, (48, 48), interpolation=cv2.INTER_AREA)
    hue, saturation, value = cv2.split(cv2.cvtColor(sample, cv2.COLOR_RGB2HSV))
    if color == "black":
        mask = value <= 65
    elif color == "white":
        mask = (saturation <= 60) & (value >= 175)
    elif color in {"gray", "grey"}:
        mask = (saturation <= 60) & (value >= 45) & (value <= 210)
    else:
        mask = np.zeros(hue.shape, dtype=bool)
        for lower, upper in HUES[color]:
            mask |= (hue >= lower) & (hue <= upper)
        mask &= (saturation >= 50) & (value >= 40)
    return float(mask.mean())


class DetectedObjectQuery:
    def __init__(self, model_path):
        self.model_path = model_path
        self.net = None

    def detect(self, frame):
        import cv2
        import numpy as np

        if self.net is None:
            self.net = cv2.dnn.readNetFromONNX(str(self.model_path))
            grids = []
            strides = []
            for stride in (8, 16, 32):
                side = 640 // stride
                y, x = np.indices((side, side), dtype=np.float32)
                grids.append(np.stack((x, y), axis=-1).reshape(-1, 2))
                strides.append(np.full((side * side, 1), stride, dtype=np.float32))
            self.grid = np.concatenate(grids)
            self.strides = np.concatenate(strides)
        width, height = frame.width, frame.height
        scale = 640 / max(width, height)
        size = max(1, int(width * scale)), max(1, int(height * scale))
        image = np.frombuffer(frame.pixels, dtype=np.uint8).reshape(height, width, 3)
        padded = np.full((640, 640, 3), 114, dtype=np.uint8)
        padded[: size[1], : size[0]] = cv2.resize(image, size)
        self.net.setInput(cv2.dnn.blobFromImage(padded))
        prediction = self.net.forward()[0]
        scores = prediction[:, 4] * prediction[:, 5:].max(axis=1)
        valid = scores >= 0.35
        if not valid.any():
            return []
        candidates = prediction[valid]
        centers = (candidates[:, :2] + self.grid[valid]) * self.strides[valid]
        sizes = np.exp(candidates[:, 2:4]) * self.strides[valid]
        boxes = np.column_stack((centers - sizes / 2, sizes))
        classes = candidates[:, 5:].argmax(axis=1)
        kept = cv2.dnn.NMSBoxesBatched(
            boxes.tolist(),
            scores[valid].tolist(),
            classes.tolist(),
            0.35,
            0.5,
        )
        regions = []
        for index in kept:
            x, y, w, h = boxes[index]
            left = max(0, math.floor(x * width / size[0]))
            top = max(0, math.floor(y * height / size[1]))
            right = min(width, math.ceil((x + w) * width / size[0]))
            bottom = min(height, math.ceil((y + h) * height / size[1]))
            if left < right and top < bottom:
                regions.append(
                    ((left, top, right, bottom), COCO_CLASSES[classes[index]])
                )
        return sorted(regions)

    def __call__(self, request, content):
        samples = {s.name: s.payload for s in request.evidence}
        frame = samples["frame"]
        detected = self.detect(frame)
        category, color = target_attributes(samples["target"])
        regions = [
            box for box, label in detected if category is None or label == category
        ]
        localization = {
            "detector": "yolox_2022nov",
            "detected_count": len(detected),
            "target_category": category,
            "requested_color": color,
            "boxes": {},
        }
        outcomes = {}
        query = ChoiceQuery(
            IDENTITY_INSTRUCTIONS, outcomes, content, {"localization": localization}
        )
        if not regions or len(regions) > 8:
            localization["status"] = (
                "no_candidates" if not regions else "too_many_candidates"
            )
            return query
        if color:
            evidence = [(box, color_fraction(frame, box, color)) for box in regions]
            localization["color_evidence"] = [
                {"box": box, "fraction": fraction} for box, fraction in evidence
            ]
            regions = [box for box, fraction in evidence if fraction >= 0.06]
            if not regions:
                localization["status"] = "color_mismatch"
                return query
        boxes = {f"region_{n}": box for n, box in enumerate(regions, 1)}
        localization["boxes"] = boxes
        if category is not None and len(regions) > 1:
            localization["status"] = "ambiguous_candidates"
            return query
        localization["status"] = "candidates"
        with Image.frombytes("RGB", (frame.width, frame.height), frame.pixels) as image:
            for name, box in boxes.items():
                center = (box[0] + box[2]) / (2 * frame.width)
                if center < 0.4:
                    direction = "target_left"
                elif center > 0.6:
                    direction = "target_right"
                else:
                    direction = "target_centered"
                outcomes[name] = direction
                with image.crop(box) as crop:
                    crop.thumbnail((384, 384))
                    content.extend(
                        ({"type": "input_text", "text": name}, png_input(crop))
                    )
        outcomes.update(target_absent="target_absent", uncertain="uncertain")
        return query
