"""Rebuild the CPU single-shot detector and evaluate the exported graph."""
from __future__ import annotations

import argparse
import shlex
import sys
from datetime import datetime, timezone
import hashlib
import itertools
import json
import math
from pathlib import Path

import cv2
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from . import CLASSES, MODELS, SIZE, STRIDE
from .detector import decode, letterbox
from .synth_dataset import sample


def network():
    layers = []
    channels = 3
    for outputs, stride in ((12, 2), (20, 2), (32, 2), (32, 1), (48, 2), (64, 1), (64, 1), (64, 1), (48, 1)):
        # Dilated features cover a close-up rocket without another downsample.
        dilation = 2 if channels == outputs == 64 else 1
        layers.extend([nn.Conv2d(channels, outputs, 3, stride, dilation, dilation=dilation, bias=False),
                       nn.BatchNorm2d(outputs), nn.LeakyReLU(.1)])
        channels = outputs
    head = nn.Conv2d(channels, 5 + len(CLASSES), 1)
    head.bias.data[0] = -3.
    return nn.Sequential(*layers, head)


def targets(boxes):
    grid = SIZE // STRIDE
    output = np.zeros((grid, grid, 6), np.float32)
    for label, cx, cy, width, height in boxes:
        x, y = cx * grid, cy * grid
        i, j = int(x), int(y)
        output[j, i] = [1., x-i-.5, y-j-.5, math.log(width*grid), math.log(height*grid), label]
    return output


def loss(output, truth):
    pred = output.permute(0, 2, 3, 1)
    positive = truth[..., 0] > 0
    obj = F.binary_cross_entropy_with_logits(pred[..., 0], truth[..., 0], reduction="none")
    focal = (pred[..., 0].sigmoid() - truth[..., 0]).square() * obj
    pos = pred[positive]
    target = truth[positive]
    if not len(pos):
        return focal.sum()
    return (focal.sum() / len(pos)
            + 3 * F.smooth_l1_loss(pos[:, 1:3], target[:, 1:3], beta=.15)
            + 2 * F.smooth_l1_loss(pos[:, 3:5], target[:, 3:5], beta=.2)
            + .6 * F.cross_entropy(pos[:, 5:], target[:, 5].long()))


def iou(a, b):
    x, y, w, h = a
    u, v, p, q = b
    overlap = max(0, min(x+w, u+p)-max(x, u)) * max(0, min(y+h, v+q)-max(y, v))
    return overlap / (w*h + p*q - overlap)


def render_dataset(folder):
    """Withhold entire blocks of four views of the same craft."""
    meta = json.loads((folder / "labels.json").read_text())
    train, validation = [], []
    for item in meta["items"]:
        (validation if item["index"] % 40 < 4 else train).append(item)
    return train, validation, meta["seed"]


def rendered(folder, records):
    for item in records:
        image = cv2.imread(str(folder / f"{item['index']}.jpg"))
        image, (x, y, w, h) = letterbox(image)
        labels = [(k, (cx*w+x)/SIZE, (cy*h+y)/SIZE, width*w/SIZE, height*h/SIZE)
                  for k, cx, cy, width, height in item["labels"]]
        yield image, labels


def evaluate(path, dataset):
    net = cv2.dnn.readNetFromONNX(str(path))
    rows = {name: [] for name in CLASSES}
    total = {name: 0 for name in CLASSES}
    for image, labels in dataset:
        ground = {name: [] for name in CLASSES}
        for label, cx, cy, w, h in labels:
            ground[CLASSES[label]].append([cx-w/2, cy-h/2, w, h])
            total[CLASSES[label]] += 1
        net.setInput(cv2.dnn.blobFromImage(image, 1/255., swapRB=True))
        for box in decode(net.forward(), threshold=.05):
            label = box["label"]
            candidates = ground[label]
            rect = [box[k] for k in ("x", "y", "w", "h")]
            match = max(candidates, key=lambda b: iou(b, rect), default=None)
            hit = match is not None and iou(match, rect) >= .5
            if hit:
                candidates.remove(match)
            rows[label].append((box["confidence"], int(hit)))
    aps = {}
    tp, n = 0, 0
    for label, results in rows.items():
        ordered = sorted(results, key=lambda item: -item[0])
        true = np.cumsum([hit for _, hit in ordered])
        recall = true / max(total[label], 1)
        precision = true / np.arange(1, len(ordered)+1)
        aps[label] = round(float(np.mean([precision[recall >= r].max(initial=0.)
                                          for r in np.linspace(0, 1, 101)])), 4)
        accepted = [hit for conf, hit in ordered if conf >= .34]
        tp += sum(accepted)
        n += len(accepted)
    return {"mAP50": round(float(np.mean(list(aps.values()))), 4), "AP50": aps,
            "precision": round(tp / max(1, n), 4), "recall": round(tp / max(1, sum(total.values())), 4),
            "confidence": .34, "iou": .5, "objects": total}


def train(args):
    cv2.setNumThreads(1)
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    train_frames, held_out, render_seed = render_dataset(args.rendered) if args.rendered else ([], [], None)
    model = network().to(memory_format=torch.channels_last)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.002)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, args.epochs, eta_min=.00008)
    config = {k: v for k, v in vars(args).items() if k not in ("out", "rendered", "checkpoint", "stop_after")}
    if train_frames:
        config.update({"render_seed": render_seed, "render_frames": len(train_frames)})
    start = 0
    if args.checkpoint and args.checkpoint.is_file():
        state = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
        if config != state["config"]:
            raise ValueError("Training configuration changed. Choose a different checkpoint path.")
        model.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        scheduler.load_state_dict(state["scheduler"])
        torch.set_rng_state(state["rng"])
        start = state["epoch"]
        print(f"Resuming from epoch {start}", flush=True)
    stop = args.epochs if args.stop_after is None else args.stop_after
    if not max(1, start) <= stop <= args.epochs:
        raise ValueError("Stop epoch must be between the current checkpoint and the scheduled epochs.")
    if start < stop:
        print("Preparing seeded training images", flush=True)
        total = args.count + len(train_frames)
        images = torch.empty((total, SIZE, SIZE, 3), dtype=torch.uint8)
        labels = []
        synthetic = (sample(args.seed+i) for i in range(args.count))
        for i, (frame, annotations) in enumerate(itertools.chain(synthetic, rendered(args.rendered, train_frames))):
            images[i] = torch.from_numpy(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            labels.append(targets(annotations))
        truth = torch.from_numpy(np.stack(labels))
    for epoch in range(start, stop):
        losses = []
        for batch in torch.randperm(total).split(args.batch):
            rgb = images[batch].float().div_(255.).permute(0, 3, 1, 2)
            optimizer.zero_grad(set_to_none=True)
            expected = truth[batch]
            if torch.rand(()) < .5:
                rgb = rgb.flip(3)
                expected = expected.flip(2)
                expected[..., 1].neg_()
            if torch.rand(()) < .5:
                rgb = (rgb * (.76 + .42 * torch.rand(()))).clamp_(0., 1.)
                rgb = F.avg_pool2d(rgb, 3, 1, 1) * .52 + rgb * .48
            error = loss(model(rgb), expected)
            error.backward()
            optimizer.step()
            losses.append(error.item())
        print(f"epoch {epoch+1}/{args.epochs} loss {np.mean(losses):.4f}", flush=True)
        scheduler.step()
        if args.checkpoint:
            args.checkpoint.parent.mkdir(parents=True, exist_ok=True)
            temp = args.checkpoint.with_suffix(".tmp")
            torch.save({"config": config, "epoch": epoch+1, "model": model.state_dict(),
                        "optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict(),
                        "rng": torch.get_rng_state()}, temp)
            temp.replace(args.checkpoint)
    model.eval()
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "asteroid_yolo.onnx"
    torch.onnx.export(model, torch.zeros(1, 3, SIZE, SIZE), str(path), input_names=["rgb"],
                      output_names=["grid"], opset_version=12, dynamo=False)
    validation_seed = args.seed + 1_000_000
    card = {"training_command":shlex.join(["python3","-m","spaceforge_mvp.mission.vision.train_detector",*sys.argv[1:]]),
            "name": "SpaceForge Grid-16", "architecture": "anchor-free YOLO-style CNN",
            "date": datetime.now(timezone.utc).date().isoformat(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "input": [1, 3, SIZE, SIZE], "classes": CLASSES, "stride": STRIDE,
            "training": {**config, "epochs": stop, "scheduled_epochs": args.epochs},
            "validation": {"seed": validation_seed, "frames": args.validation,
                           "dataset": "held-out procedural images"},
            "metrics": evaluate(path, (sample(validation_seed+i) for i in range(args.validation))),
            "limitations": "Synthetic images only. No flight safety or real-world accuracy claims."}
    if train_frames:
        card["studio_validation"] = {"frames": len(held_out), "dataset": "held-out WebGL renders",
                                     "metrics": evaluate(path, rendered(args.rendered, held_out))}
        print(json.dumps(card["studio_validation"]), flush=True)
    (args.out / "model_card.json").write_text(json.dumps(card, indent=2) + "\n")
    print(json.dumps(card["metrics"]), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=31415)
    parser.add_argument("--count", type=int, default=4096)
    parser.add_argument("--validation", type=int, default=400)
    parser.add_argument("--epochs", type=int, default=18)
    parser.add_argument("--stop-after", type=int, help="Evaluate and export an early epoch without shortening the learning rate schedule")
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--checkpoint", type=Path, help="Save and resume each completed epoch here")
    parser.add_argument("--rendered", type=Path, help="Folder created by render_samples.cjs")
    parser.add_argument("--out", type=Path, default=MODELS)
    train(parser.parse_args())
