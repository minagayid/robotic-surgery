# Regulatory and quality pathway

Planning only; not legal advice. A surgical robot is a regulated medical device
in every target market, and a veterinary device under a separate regime.

## Classification snapshots

- **United States (FDA):** a computer-controlled surgical instrument is
  generally Class II, often via 510(k) with a predicate, and may need a De Novo
  if no predicate exists for the specific autonomy claim. Software as a medical
  device guidance and the IMDRF risk framework apply to the autonomy ladder.
- **European Union (MDR 2017/745):** likely Class IIb or III depending on
  duration and invasiveness; a Notified Body, clinical evaluation, and
  post-market surveillance are required. IEC 62304 software lifecycle, IEC
  62366-1 usability, ISO 14971 risk management, and IEC 80601-2-78 are the
  working standards.
- **Veterinary:** regulated by the veterinary medicines/device rules of the
  jurisdiction and by facility and animal-welfare approval, not by the human
  device pathway. It is not a shortcut to human use.

## What the software already supports

- Software lifecycle evidence: versioned requirements by module, unit tests,
  CI, and a deterministic build (`IEC 62304` classes B/C still need formal
  requirements traceability, which this repository does not yet maintain).
- Risk management inputs: a hazard table with controls and test evidence
  ([SAFETY_CASE.md](SAFETY_CASE.md)).
- Change control: git history, one commit per coherent change, CI on every push.
- Audit trail: hash-chained event journal per case.
- Autonomy governance: hard S3 ceiling in code, refused above it.

## What is missing

1. A quality management system (ISO 13485) and design history file.
2. Formal requirements traceability from hazard to requirement to test.
3. Clinical evaluation and a prespecified clinical investigation.
4. Human-factors validation of the console and alarms.
5. Cybersecurity risk assessment, SBOM, signed updates, and secure boot.
6. Biocompatibility and reprocessing validation for patient-contacting parts.
7. A regulatory strategy decision: predicate-based 510(k) versus De Novo,
   and which single procedure and population is the first claim.
