# Offline flight vision

Studio ships a 633 KiB, anchor-free, single-shot detector in
[models/asteroid_yolo.onnx](models/asteroid_yolo.onnx). It is a small custom PyTorch network
exported to ONNX and run by OpenCV DNN on CPU. The class order in
[classes.json](models/classes.json) is asteroid, debris, rocket, landing pad and station.
These are simulated objects. Vision is an optional display feature and never controls flight.

## Input and results

The browser captures the WebGL canvas before drawing boxes, at up to four JPEGs per second.
`POST /api/vision/detect` accepts JSON with one of `image_jpeg_base64` or `image_base64`,
optional matching `width` and `height`, and `source` set to `live` or `replay`. JPEGs are limited
to 1,500,000 bytes, 4,194,304 pixels and 4,096 pixels per dimension. Frames stay in memory.

The detector letterboxes to 320×320 RGB. On a 20×20 grid it predicts objectness, center
offsets, log sizes and class scores. Sigmoid objectness times the highest softmax probability
gives confidence. The cutoff is 0.34 and class-wise non-maximum suppression uses IoU 0.4.
The response contains `backend`, `inference_ms` and `detections`. Each box contains `label`,
`confidence`, top-left `x` and `y`, and extents `w` and `h` relative to the original image (0–1).
`GET /api/vision/model` returns the active backend, classes and model card.
For ONNX detections, the display and recordings hide asteroid and debris scores below 0.50
to reduce false alarms from fins and exhaust. The API still returns those boxes.

If weights are missing or OpenCV cannot run the graph, the classical backend uses contour
geometry, contrast and color. Its fixed confidence is a heuristic. If OpenCV itself is
unavailable, the API returns 503 and the rest of Studio remains usable.

## Evaluation

The [model card](models/model_card.json) records the SHA-256 digest, seeds, date, sample
counts and per-class metrics. The shipped checkpoint was evaluated through OpenCV.

| Held-out images | mAP@0.5 | Precision | Recall |
| --- | ---: | ---: | ---: |
| 400 procedural composites | 0.9450 | 0.9499 | 0.9397 |
| 360 WebGL renders | 0.7376 | 0.7295 | 0.7577 |

Average precision uses 101 recall levels at IoU 0.5 with candidates above 0.05.
Precision and recall use the runtime confidence threshold. Both sets are synthetic.
The WebGL set holds out groups of views, but uses the same renderer and designs as training.
Mesh projections approximate the visible boxes and can include occluded parts. Small debris,
overlapping objects, very wide views and unusual paint or lighting can produce errors.
These numbers say nothing about real spacecraft imagery or flight safety.

## Rebuild

Use [the Studio development setup](../../../docs/mission_studio.md#development-checks)
with the local server on port 8000 and `NODE_PATH` set. The training-only exporter used
`onnx==1.17.0` with CPU PyTorch. Install the exporter in the development environment.
A full run holds the training images in RAM and uses several GB.

```bash
python3 -m pip install onnx==1.17.0
export NODE_PATH="$PWD/runs/studio-tools/node_modules"
node spaceforge_mvp/mission/vision/render_samples.cjs runs/vision-frames 3600 9182
python3 -m spaceforge_mvp.mission.vision.train_detector \
  --count 4096 --validation 400 --seed 31415 --epochs 22 --stop-after 16 \
  --batch 32 --threads 4 --rendered runs/vision-frames \
  --checkpoint runs/grid.pt --out runs/grid-export
```

The shipped weights came from epoch 16 of a 22-epoch cosine schedule. We selected this
checkpoint for its WebGL validation score. Repeating the same
command resumes at the last complete checkpoint or exports it again. Omit `--stop-after` to
continue through epoch 22. Use a new checkpoint for changed training settings or images.
The renderer generates JPEGs and projected mesh labels across the goals, cameras and designs.
Four consecutive views out of every 40 go to validation. Rendering and floating-point
differences between machines or renderer revisions may change metrics and hashes.

The trainer generates the remaining data directly in memory with varied planet limbs,
starfields, rotations, lighting, blur, occlusion, noise and distractors. To inspect the
procedural data as images and YOLO text labels, run

```bash
python3 -m spaceforge_mvp.mission.vision.synth_dataset runs/vision-samples --count 100 --seed 31415
```

Review both validation sets before replacing the bundled weights. Copy the new ONNX and
model card together into `spaceforge_mvp/mission/vision/models/`, restart the server and run
`pytest -q spaceforge_mvp/tests/test_studio_vision.py` plus the browser smoke test.
