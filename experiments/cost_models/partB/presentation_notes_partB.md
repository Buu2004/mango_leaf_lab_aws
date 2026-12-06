# Part B Presentation Notes: Trade-offs Between Model Size, Accuracy, Resources and Cloud Cost

All figures are in `partB/figures/`, and the full report is `partB/report_partB.md`. Number labels: Kaggle-measured (measured by us on Kaggle), AWS-measured (measured by Alex on Lambda), Estimated (derived cost estimates).

## Slide 1: Research question and method

- Question: does a larger model give better accuracy, and how much more compute and cloud cost does it require?
- We compare five models already trained by others, without retraining them: EfficientNetB0 (the baseline used by the current system), MobileNetV2, ResNet50, EfficientNetB5 and EfficientNetB7.
- Uniform measurement: Kaggle CPU, single thread (the same as the Lambda worker), batch size 1, 10 warm-up runs, 3 × 50 repeated measurements.
- Cost: Alex's AWS measurements for B0 serve as the baseline, and the cost of each model is extrapolated from the differences measured on Kaggle (Estimated). The estimated B0 cost of 0.0278 USD per 1,000 predictions is almost identical to the measured 0.0279, which indicates that the method is reliable.

## Slide 2: Larger models cost more but are not more accurate (Figure b1)

- B7 has 14.7 times as many parameters as B0 and 3.1 times the Estimated cost (0.0853 vs 0.0278 USD per 1,000 predictions), with no gain in accuracy.
- B5 costs 2.1 times as much and is actually less accurate.
- B0, MobileNetV2 and ResNet50 lie on the Pareto frontier; B5 and B7 do not.
- Suggested wording: "On this dataset, a larger model only adds cost; it does not buy any accuracy."

## Slide 3: Compute resources (Figure b2)

- Latency: MobileNetV2 27 ms, B0 46 ms, ResNet50 144 ms, B5 196 ms, B7 362 ms (B7 is 7.8 times slower).
- Memory: TensorFlow itself uses about 820 MB, so the total memory of B7 is only 55% higher (1,494 vs 966 MB); the Lambda function only needs to go from 1,024 MB to 1,664 MB.
- Load time: 9 seconds for B7 and 2 seconds for B0; the estimated cold start rises from 11.4 to 21.5 seconds, which users will notice.

## Slide 4: Cloud cost and EC2 break-even (Figure b3)

- At 100,000 predictions per month: about 2.8 USD for B0 and about 8.5 USD for B7. B0 stays within the Lambda free tier up to about 240,000 predictions per month, B7 only up to 78,000.
- Break-even against EC2 t3.medium (38.54 USD per month): 1.39 million predictions per month for B0, 450,000 for B7.
- Link to Part A and the professor's feedback: larger models do reach the point where "EC2 is the better deal" sooner, but at our traffic levels Lambda is still the cheapest option.

## Slide 5: Data leakage (Figure b4)

- The 4,000 images in MangoLeafBD were generated from the same set of leaves through augmentation such as rotation and cropping. All three authors used random splits.
- Instead of relying on file names, we compared images using MD5, perceptual hashing and image features: in each author's test set, at least 12–15% of the images have a near-identical twin in the training set. At a feature similarity of ≥ 0.98 the proportion is about 25%, and visual inspection shows that most pairs near the threshold are also the same leaf, so the true proportion is higher.
- Conclusion: the 97–100% accuracies reported online partly reflect memorisation of the test images, so the 1–2% differences between the three models cannot be treated as real differences.

## Slide 6: Recommendation

- Keep deploying EfficientNetB0 on Lambda: its accuracy is in the top group, it is fast, its cost is among the lowest, and it has already been measured on AWS.
- If cost or speed becomes more important in future: MobileNetV2 is 21% cheaper and 1.7 times faster, but 4–7 percentage points less accurate.
- B5 and B7 are not worth it: they cost 2–3 times as much without any gain in accuracy.

## Additional finding (for Minh)

- The repo's `ml/model.py` loads the `.h5` file with `load_weights`, and TensorFlow 2.22.0rc1, which the worker pins, uses Keras 3; with this loading method the normalisation is not applied. We confirmed this by running the repo's own code under TF 2.22: the normalisation mean is 0, not the ImageNet values. In simulation, accuracy drops from 0.984 to 0.866.
- The fix only requires one call to `finalize_state()` after `load_weights`, and it does not affect latency or cost. Check script: `scripts/check_worker_normalization.py`.

## Limitations (answers if asked)

- The models come from different authors, with different training procedures and data splits; we only evaluate them and do not retrain them.
- Kaggle's current file order differs from the order the authors had at the time, so their test sets cannot be reconstructed. Accuracy is therefore based on the authors' published figures; our own computed values serve only as a secondary check.
- A Kaggle CPU is not a Lambda CPU, so Lambda latency and cost for the non-baseline models are Estimated.
