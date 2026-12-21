"""Generate the printable phantom target as a PDF at exact known dimensions.

The page is A4, the target is 120 x 90 mm, and every element is placed from the
same millimetre coordinates the tracker expects (``FiducialTarget``), so a
photograph of the printed page registers against the software without a second
source of truth. A 100 mm scale line lets the user confirm the printer did not
rescale the page.

    python scripts/make_phantom_target.py --out /downloads/phantom-target-120x90mm.pdf
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from robotic_surgery.surgical.perception import FiducialTarget

MM = 72.0 / 25.4  # PDF points per millimetre
PAGE_W_MM = 210.0
PAGE_H_MM = 297.0


class Pdf:
    """A minimal single-page PDF writer: lines, rectangles, circles and text."""

    def __init__(self) -> None:
        self.ops: list[str] = []

    def _pt(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        return (x_mm * MM, y_mm * MM)

    def line(self, x1: float, y1: float, x2: float, y2: float, width_mm: float = 0.3, color: tuple[float, float, float] = (0, 0, 0)) -> None:
        ax, ay = self._pt(x1, y1)
        bx, by = self._pt(x2, y2)
        r, g, b = color
        self.ops.append(f"{r:.3f} {g:.3f} {b:.3f} RG {width_mm * MM:.3f} w {ax:.3f} {ay:.3f} m {bx:.3f} {by:.3f} l S")

    def rect(self, x: float, y: float, w: float, h: float, *, fill: tuple[float, float, float] | None = None, stroke: tuple[float, float, float] | None = None, width_mm: float = 0.3) -> None:
        px, py = self._pt(x, y)
        pw, ph = w * MM, h * MM
        if fill:
            r, g, b = fill
            self.ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg {px:.3f} {py:.3f} {pw:.3f} {ph:.3f} re f")
        if stroke:
            r, g, b = stroke
            self.ops.append(f"{r:.3f} {g:.3f} {b:.3f} RG {width_mm * MM:.3f} w {px:.3f} {py:.3f} {pw:.3f} {ph:.3f} re S")

    def circle(self, cx: float, cy: float, radius: float, color: tuple[float, float, float]) -> None:
        x, y = self._pt(cx - radius, cy - radius)
        size = 2 * radius * MM
        k = 0.5523
        r, g, b = color
        c = size / 2 * k
        self.ops.append(
            f"{r:.3f} {g:.3f} {b:.3f} rg {x:.3f} {y + size / 2:.3f} m "
            f"{x:.3f} {y + size / 2 + c:.3f} {x + size / 2 - c:.3f} {y + size:.3f} {x + size / 2:.3f} {y + size:.3f} c "
            f"{x + size / 2 + c:.3f} {y + size:.3f} {x + size:.3f} {y + size / 2 + c:.3f} {x + size:.3f} {y + size / 2:.3f} c "
            f"{x + size:.3f} {y + size / 2 - c:.3f} {x + size / 2 + c:.3f} {y:.3f} {x + size / 2:.3f} {y:.3f} c "
            f"{x + size / 2 - c:.3f} {y:.3f} {x:.3f} {y + size / 2 - c:.3f} {x:.3f} {y + size / 2:.3f} c f"
        )

    def text(self, x: float, y: float, size_pt: float, message: str, color: tuple[float, float, float] = (0, 0, 0)) -> None:
        px, py = self._pt(x, y)
        r, g, b = color
        escaped = message.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        self.ops.append(f"BT {r:.3f} {g:.3f} {b:.3f} rg /F1 {size_pt:.1f} Tf {px:.3f} {py:.3f} Td ({escaped}) Tj ET")

    def build(self) -> bytes:
        content = "\n".join(self.ops).encode("ascii")
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W_MM * MM:.3f} {PAGE_H_MM * MM:.3f}] "
                "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
            ).encode("ascii"),
            b"<< /Length " + str(len(content)).encode("ascii") + b" >>\nstream\n" + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        out = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for index, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{index} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
        xref = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for offset in offsets[1:]:
            out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
        out.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
        return bytes(out)


def build_target(path: Path, target: FiducialTarget) -> Path:
    """Draw the target at 1:1 millimetres, with a 100 mm scale check."""
    pdf = Pdf()
    origin_x = (PAGE_W_MM - target.width_mm) / 2.0
    origin_y = 185.0  # top edge of the sheet, measured from the page top

    def page_x(plane_x: float) -> float:
        return origin_x + plane_x

    def page_y(plane_y: float) -> float:
        # Plane y grows downward from the sheet's top edge; PDF y grows upward.
        return PAGE_H_MM - origin_y - plane_y

    pdf.text(20, PAGE_H_MM - 20, 13, "Robotic surgery phantom target - 120 x 90 mm")
    pdf.text(20, PAGE_H_MM - 27, 9, "Print at 100% (no fit-to-page, no scaling). Measure the 100 mm line with a ruler before use.")
    pdf.text(20, PAGE_H_MM - 33, 9, "The four corner markers, the direction bar and the keep-out box are the registration reference.")

    pdf.rect(page_x(0), page_y(target.height_mm), target.width_mm, target.height_mm, stroke=(0.75, 0.75, 0.75), width_mm=0.2)
    for index, (corner_x, corner_y) in enumerate(target.corners):
        size = target.corner_size(index)
        pdf.rect(page_x(corner_x) - size / 2.0, page_y(corner_y) - size / 2.0, size, size, fill=(0, 0, 0))
    bar_w, bar_h = target.bar_size_mm
    pdf.rect(page_x(target.bar_center_mm[0]) - bar_w / 2.0, page_y(target.bar_center_mm[1]) - bar_h / 2.0, bar_w, bar_h, fill=(0, 0, 0))
    keep_x, keep_y = target.keep_out_center_mm
    keep_w, keep_h = target.keep_out_half_mm
    pdf.rect(page_x(keep_x - keep_w), page_y(keep_y + keep_h), 2 * keep_w, 2 * keep_h, stroke=(0.1, 0.25, 0.85), width_mm=0.4)
    pdf.text(page_x(keep_x - keep_w) - 22, page_y(keep_y + keep_h) + 1, 7, "keep-out")

    # 100 mm scale check, below the sheet.
    scale_y = page_y(target.height_mm) - 22
    pdf.line(page_x(0), scale_y, page_x(100.0), scale_y, width_mm=0.5)
    for tick in (0.0, 50.0, 100.0):
        pdf.line(page_x(tick), scale_y - 3, page_x(tick), scale_y + 3, width_mm=0.5)
    pdf.text(page_x(0), scale_y - 9, 9, "100 mm - measure this line; if it is not 100 mm the page was rescaled")
    pdf.text(page_x(0), scale_y - 16, 8, "Sheet: 120 x 90 mm. Corner markers: 12 mm (top-left 6.6 mm). Direction bar: 5 x 2 mm at (30, 12) mm.")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pdf.build())
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="/downloads/phantom-target-120x90mm.pdf")
    args = parser.parse_args()
    target = FiducialTarget()
    path = build_target(Path(args.out), target)
    print(f"wrote {path} ({path.stat().st_size} bytes)")
    print(f"sheet {target.width_mm:.0f} x {target.height_mm:.0f} mm on A4, scale check 100 mm")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
