# Access packet: the corpora that are form-gated

Everything here is free and openly available. None of it needs payment. Each one
asks for a named researcher, an affiliation and a research purpose, and some ask
for a signature on a data-use declaration. That is why the agent cannot do it
for you.

Source for the first four: the CAMMA dataset index, https://camma.unistra.fr/datasets/

| Corpus | What you get | Licence | Where to ask |
|---|---|---|---|
| AutoLaparo | 21 laparoscopic hysterectomy videos, 7 phases, 23 h | CC BY-NC-SA 4.0 | https://autolaparo.github.io/ , "request form" link under Download |
| m2cai16-workflow | 41 laparoscopic cholecystectomy videos, 8 phases | not stated on the page | CAMMA index, "m2cai16-workflow request" link |
| MultiBypass140 | laparoscopic gastric bypass, phases + steps + adverse events | CC BY-NC-SA 4.0 | https://github.com/CAMMA-public/MultiBypass140 |
| PhaKIR | 13 cholecystectomy videos, 8 phases, instrument keypoints | CC BY-NC-SA 4.0 | https://zenodo.org/records/15740620 (Zenodo account, then Request access) |
| EgoSurgery-Phase | ~15 h of real open-surgery video, 9 phases | CC BY-NC-SA 4.0 | https://github.com/Fujiry0/EgoSurgery , Google form |
| HeiChole | 33 cholecystectomy videos, 7 phases framewise, actions, skill | CC BY-NC-SA | https://www.synapse.org/Synapse:syn18824884 |
| JIGSAWS | da Vinci kinematics, gesture labels, 8 surgeons | academic-use declaration | https://cirl.lcsr.jhu.edu/research/hmm/datasets/jigsaws_release/ |
| CATARACTS | 50 cataract videos, 19 steps, ~9 h | Creative Commons Attribution | https://ieee-dataport.org/open-access/cataracts , free IEEE account |

Already used, no form needed: Cholec80, direct download from CAMMA's own storage at
https://s3.unistra.fr/camma_public/datasets/cholec80/cholec80.zip , CC BY-NC-SA 4.0.

## Reusable research-purpose statement

Paste into the free-text field on each form, adjusting the last clause:

> I am building an open-source research pipeline for surgical workflow
> recognition: a model that identifies which step of an operation is in progress
> from endoscopic video. The work is non-commercial, the code is published openly,
> and any model trained on the data will be released under the same
> non-commercial share-alike terms as the source corpus. The intended use is
> workflow awareness and surgical training research, not clinical decision-making
> or device control. I will cite the dataset's own publication in all outputs.

## What to expect

Approval is usually a few days, and some of these ask a follow-up question before
granting access. If a form asks for an institutional email and you do not have
one, that is the field most likely to slow things down; a personal address with a
clear project description often still gets through, but it is not guaranteed.
