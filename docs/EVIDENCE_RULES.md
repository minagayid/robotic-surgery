# Evidence rules: make the artifact cross the boundary

Written 2026-12-21, after three failures of the same kind in one project on one
afternoon. Each one looked like a result and was not one, and each failed in the
same way: the work happened somewhere the repository cannot reach.

| What was claimed | What was true | What was missing |
|---|---|---|
| The learned laparoscopic policy scores 17/20 | The committed weights score 16/20 on fresh episodes; the training script, re-run, reaches 8-9/20 | The checkpoint crossed into the repository; the procedure that produced it did not |
| MultiBypass140 carries suturing as a labelled step | It carries defect-closing and staple-line reinforcement, 38 per cent of labelled frames, and no step named suturing | The claim crossed into the page; the label files that would have shown it had not been read |
| The MuJoCo port reproduces the task at 0.96 mm | The port's code was never committed; it lived in a sandbox that no longer exists | The prose crossed into the repository; the code did not |
| The suite passes, 280 tests, one skip | pytest collects 345: 47 learning-pipeline functions and 18 anatomy classes are written in a style `unittest` discovery does not collect | The collector was narrower than the suite, and the number travelled in a message instead of being attached to the commit |
| The console change was tested and green | The page rendered blank: a join in the page script had a real newline inside a string literal instead of an escape, so the whole script failed to parse | The screen was never rendered. The payload was correct, the JSON was correct, the tests passed, and the console showed nothing |

Status, 2026-12-22: the first row is closed. `sim/laparoscopic/train_bc.py`
now regenerates its own checkpoint from 160 noisy demonstrations in 27 seconds,
and the regenerated policy scores 40/40 on the held-out block and 40/40 on a
fresh one; the procedure and the numbers are in
[docs/LAPAROSCOPIC_SIM.md](LAPAROSCOPIC_SIM.md#what-made-it-reproducible-2026-12-22).
The row stays as written because the lesson is what it records, not the number.

## The rules that follow

1. **A number is only as good as the command that regenerates it.** If the
   command is not in the repository, the number is a rumour, and it gets marked
   as one rather than quoted.
2. **Split selection from reporting.** Choose on one block, report on another,
   and write both block sizes down. A number chosen and reported on the same
   episodes flatters itself.
3. **Report the count from the collector that sees everything, and read it from
   the run.** `unittest discover` is narrower than the suite it claims to run. The
   number that counts is the one printed by the workflow on the commit, because
   anyone can open it; a number in a message is a report, not a check.
4. **A payload is not a screen.** Anything a person reads has to be rendered and
   looked at before it is called done. The 29 December console commit had a green
   suite, a correct state payload and a blank page, and only a headless screenshot
   found it - the tests were asserting what the server sent, not what the page
   showed.
5. **Read the source, not the summary.** Licences, label statistics and dataset
   access routes come from the publisher's own page or files, checked the day
   they are quoted, not from a paper's abstract or a previous agent's report.
6. **When a claim is withdrawn, say so where it was made.** The old number stays
   visible next to the correction, so a reader who saw it earlier learns what
   changed and why.
7. **Every artifact a result depends on crosses the boundary**: code, weights,
   label files, the seed, the fold, and the number of videos it actually saw.
