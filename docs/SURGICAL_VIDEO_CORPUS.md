# Surgical video corpus: what exists, what is usable, what is not

Updated 2026-12-16. Every licence below was read at the source named in the row,
not assumed. Where a source does not state a licence, the row says so rather than
guessing.

This document exists because the volume of surgical video that appears free
online is not the same thing as video that may be trained on. Those two sets are
very different sizes, and the difference is the whole point.

## The rule applied here

A corpus is admitted only if its own publisher states a licence that permits
research use, and the bytes come from that publisher or a mirror verified against
it. A dataset page whose licence field reads "Unknown", or a video platform whose
terms forbid downloading, is excluded no matter how much video it holds.

## Admitted: openly licensed, obtained

| Corpus | Content | Phase/step labels | Video | Licence | Access |
|---|---|---|---|---|---|
| Cholec80 | 80 laparoscopic cholecystectomy videos, 13 surgeons, 25 fps, 854x480 | 7 phases, every frame at 25 fps, defined by a senior surgeon | 51.25 h, 4,612,532 labelled frames | CC BY-NC-SA 4.0 | Direct download, no form: `https://s3.unistra.fr/camma_public/datasets/cholec80/cholec80.zip` |

Cholec80 measured from the publisher's own 80 phase files, read 2026-12-16:
videos run 12.3 to 99.9 minutes, median 35.1. Phase balance over the whole corpus:

| Phase | Frames | Share | Minutes |
|---|---|---|---|
| CalotTriangleDissection | 1,870,651 | 40.6% | 1,247 |
| GallbladderDissection | 1,460,825 | 31.7% | 974 |
| CleaningCoagulation | 358,303 | 7.8% | 239 |
| ClippingCutting | 352,000 | 7.6% | 235 |
| Preparation | 214,301 | 4.6% | 143 |
| GallbladderPackaging | 190,450 | 4.1% | 127 |
| GallbladderRetraction | 166,002 | 3.6% | 111 |

Read that balance carefully. The two exposure and dissection phases are 72% of the
corpus, and the precise step, clipping and cutting, is 7.6%. A model trained
without class weighting will simply never predict it, which is why the loss here
is class-balanced.

Split used, following the publisher's own README: videos 1-32 train (19.7 h),
33-40 validation (4.3 h), 41-80 test (27.3 h).

That is the corpus this repository trains its workflow model on. It is the
canonical phase-recognition benchmark and its official protocol is stated in its
own README: the first forty videos are the fine-tuning subset, the rest the
evaluation subset. This repository uses videos 1-32 for training, 33-40 for
validation and 41-80 for test, so the corpus owner's boundary is respected and no
test video informs any decision.

## Admitted by licence, blocked by access

Free, non-commercial, and obtainable only by filling a request form that asks for
a named researcher, an affiliation and a research purpose, sometimes a signature.
See `docs/DATA_ACCESS_PACKET.md`.

| Corpus | Content | Phase/step labels | Video | Licence | Gate |
|---|---|---|---|---|---|
| AutoLaparo | 21 laparoscopic hysterectomy videos, CUHK | 7 phases | 23.1 h | CC BY-NC-SA 4.0 | request form |
| CATARACTS | 50 cataract surgery videos, Brest | 19 steps plus tool presence | about 9 h | Creative Commons Attribution | free IEEE DataPort account |
| HeiChole | 33 laparoscopic cholecystectomy videos | 7 phases framewise, plus actions and skill | not stated | CC BY-NC-SA | Synapse registration |
| MultiBypass140 | laparoscopic Roux-en-Y gastric bypass, multicentric | phases, steps, adverse events | not stated | CC BY-NC-SA 4.0 | direct download from s3.unistra.fr, no form (verified 2026-12-21 in the dataset's own README) |
| PhaKIR | 13 laparoscopic cholecystectomy videos | 8 phases, instrument keypoints | not stated | CC BY-NC-SA 4.0 | Zenodo request access |
| EgoSurgery-Phase | real open-surgery video, egocentric head camera | 9 phases | about 15 h | CC BY-NC-SA 4.0 | Google form |
| m2cai16-workflow | 41 laparoscopic cholecystectomy videos | 8 phases | not stated | not stated on the publisher page | request form |
| CholecT50 / CholecT45 | 50 / 45 laparoscopic cholecystectomy videos | instrument-verb-target triplets at 1 fps, phase labels included | overlaps Cholec80 | CC BY-NC-SA 4.0 | request form, a Google Form (verified 2026-12-21 in the dataset's own download page) |
| CholecTrack20 | 20 laparoscopic cholecystectomy videos | phases plus multi-tool tracking | not stated | as CAMMA's other sets | request |
| Endoscapes | 201 laparoscopic videos | scene segmentation, critical view of safety | not stated | as CAMMA's other sets | request |
| JIGSAWS | 8 surgeons, suturing / knot tying / needle passing on da Vinci | gesture labels plus real robot kinematics | bench-top | academic-use declaration | request form |
| SurgVU / EndoVis | da Vinci training-exercise video | tool presence, task labels | over 840 h reported | challenge-specific | challenge rules |

Two of those rows are worth naming plainly. JIGSAWS is the only public set with
real da Vinci joint kinematics, which is what a robot-learning half of this
project actually needs, and it is behind an academic-use declaration. SurgVU is by
far the largest at over 840 hours, but it is simulator and dry-lab training
video, not patient operations, so its labels describe exercises rather than
procedure steps.

## Admitted for a different task, not workflow

| Corpus | Content | Why not phases |
|---|---|---|
| Dresden Surgical Anatomy Dataset | 13,195 laparoscopic images from 32 robot-assisted rectal resections, CC BY | semantic organ segmentation and organ-presence labels; no temporal phase annotation |
| SCARED, EndoSLAM, MVOR | porcine cadaver anatomy, endoscopy pose, operating-room pose | geometry, calibration and pose ground truth; no procedure phases |
| SAGES CVS Challenge | laparoscopic videos with critical-view-of-safety assessment | a safety-quality judgement, not a step sequence |

## Dental

There is no dental surgical phase corpus of usable size.

- `OralSurgery/dental-implant-surgery-sample` on Hugging Face, CC BY 4.0, eight
  phases across about 9,600 frames. One case, three cameras, and its own metadata
  tags the annotations as machine-generated. A useful demo of the annotation
  format; not a training corpus.
- The public dental sets that do exist (Tufts Dental Database, DENTEX and similar)
  are panoramic radiographs, not video, so they carry no step order at all.

## Veterinary

Nothing usable. The nearest thing found is a figshare record of in-vivo and
ex-vivo animal trial video from the AI-Endo work, with four phases (marking,
injection, dissection, idle). It is animal trial material for a human endoscopy
system, its licence could not be read at the source, and four coarse phases across
a handful of trials would not train a workflow model. This stays a stated gap.

## Excluded: video platforms

YouTube, and any similar platform, is excluded on its own terms, not on a
judgement about the uploader. Its Terms of Service prohibit users from trying to
"access, reproduce, download, distribute, transmit, broadcast, display, sell,
license, alter, modify or otherwise use any part of the Service or any Content"
except as expressly authorised by the Service or with prior written permission
from YouTube and the rights holders, and separately prohibit accessing the Service
"using any automated means (such as robots, botnets or scrapers)". Source:
`https://www.youtube.com/t/terms`, section on permitted use, read 2026-12-16.

So the large volume of free surgical video on video platforms is not a training
corpus, and this project does not scrape it.

## Excluded: paid stock footage

Buying footage does not solve this. Getty Images' content licence agreement,
section 11, states that unless explicitly authorised in the invoice or licence,
licensees "may not use content ... for any machine learning and/or artificial
intelligence purposes", and defines training to include developing, building,
improving, fine-tuning or evaluating any machine learning technology. Source:
`https://www.gettyimages.co.uk/eula`, read 2026-12-16. A training use therefore
needs a bespoke agreement with the rights holder, which is a negotiation rather
than a listed price.

## Excluded: mirrors with unknown rights

Kaggle hosts several re-uploads of surgical corpora whose licence field reads
"Unknown" and whose provenance cannot be checked, including at least two copies of
Cholec80 itself. They are not used as a source of record. Where a mirror was used
at all, its bytes were checked against the publisher's own release first: the
Cholec80 mirror in use carries the canonical annotations and matches the canonical
archive's frame counts, and the canonical archive is named above so anyone can
reproduce from the publisher directly.

## What the corpus has no data for at all

Suturing is the honest example, and it is worth stating without softening: this
project has **no suturing training data of any kind**. Not a small share, not a
hard class, zero frames and zero labels. The corpora it trains on are
laparoscopic cholecystectomy (Cholec80, CholecSeg8k) and gastrointestinal
endoscopy (Kvasir), and neither contains suturing. Cutting appears only as a
coarse phase (`ClippingCutting`, 7.6 per cent of Cholec80) and never as a
fine-grained action label.

Two openly licensed sets would close part of that gap, and both stay inside the
project's rule that data is free and open:

| Corpus | What it adds | Licence | Access without anyone signing |
|---|---|---|---|
| CholecT50 | 50 videos, 100.9K frames at 1 fps, annotated as instrument-verb-target triplets (10 verbs, 15 targets, 6 instruments) plus phases. This is the fine-grained interaction labelling the current models have none of: grasp, retract, dissect, coagulate, clip, cut. | CC BY-NC-SA 4.0 | **No.** The dataset's own download page requires a request form (Google Form). Filling it means submitting a name and email and accepting the licence, so it is the owner's decision, not an assistant's. |
| MultiBypass140 | 140 laparoscopic Roux-en-Y gastric bypass videos from Strasbourg and Bern, 14 phases and 46 steps. Its step ontology has no label called "suturing", but it carries the suturing work under other names: defect closing and staple-line reinforcement steps are 38 per cent of the labelled frames (gastrojejunal defect closing 16.4 per cent, jejunojejunal 14.1, mesenteric 4.2, Petersen space 3.2, plus the reinforcement steps). A model trained on it learns "close a defect", not "suture". | CC BY-NC-SA 4.0 | **Yes.** Direct download from s3.unistra.fr with no form; the licence is accepted by downloading. It has no pixel masks, so it fixes the phase and step side of the gap and not the segmentation side. |

**Labels taken 2026-12-21; the video is abandoned, not scheduled.** The
annotation repository (all 140 videos, phases and steps, 177 MB) is in hand and
the label statistics above are read from those files, not from the paper.

The video archives are 392 GB in total (91.7, 72.8, 89.0 and 138.2 GB, plus two
small ones). This project's persistent workspace has a 1 GB budget, so the video
has no home here: a 1.65 GB slice was fetched, measured at 20 MB/s aggregate
over 8 connections, and removed to stay inside the budget. At that rate the
transfer is about five and a half hours of continuous transfer for data we
cannot yet train on.

That is a no, not a delay. No plan in this repository depends on the video
arriving, and `scripts/fetch_multibypass140.py` is parked rather than on the
critical path: if storage appears it resumes from the manifest, with a SHA-256
per archive recorded beside the data. Until then any work on this corpus uses
labels only, and any number produced from it must name the fold and the number of
videos it actually saw.

Both licences are non-commercial. Under the project's own rule that means
research only: nothing derived from either set may sit behind a paid product, a
subscription or anything offered for sale. That restriction travels with the
weights and the benchmarks, not just with the download.
